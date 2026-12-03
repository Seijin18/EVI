"""Servidor web local (127.0.0.1): página do painel, blocos parciais e os POST de controle.

Proteções:
- Host precisa ser 127.0.0.1:<porta> ou localhost:<porta> (senão 400): barra DNS rebinding;
- POST só com Origin http://127.0.0.1:<porta> e o token da página (senão 403);
- POST de controle em duas etapas: /preparar devolve a confirmação com um nonce de uso único;
  só /confirmar com esse nonce roda algo (e reavalia o estado antes).
"""

from __future__ import annotations

import hmac
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

import anyio.to_thread
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup, escape

from . import leitores, marca
from .config import Config
from .controle import Controle, Recusa
from .monitor import Monitor, texto_modo_jogo, texto_pausada

AQUI = Path(__file__).resolve().parent
BLOCOS = ("evi", "hoje", "dia", "missoes", "notificacoes", "pc", "melhorias")
TITULOS = {"evi": "EVI", "hoje": "Hoje", "dia": "Dia do orquestrador", "missoes": "Missões",
           "notificacoes": "Notificações", "pc": "PC", "melhorias": "Melhorias"}
INTERVALOS = {"evi": 15, "hoje": 300, "dia": 30, "missoes": 30, "notificacoes": 15, "pc": 15,
              "melhorias": 30}
NONCE_VIDA = 120.0
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

TEMAS = ("auto", "lua", "toca")  # auto segue o claro/escuro do Windows

_EXT_RE = re.compile(r"«externo:([^»]{0,40})»(.*?)«/externo»", re.S)


def marcar_externo(linha: str) -> Markup:
    """Escapa uma linha e marca os trechos «externo» dela (para texto sem quebra de linha)."""
    return Markup("").join(linhas_externo(linha)) if linha else Markup("")


def linhas_externo(texto: str | None, maximo: int = 60) -> list[Markup]:
    """Marca os trechos «externo» no texto INTEIRO e só depois quebra em linhas: o conteúdo de
    terceiros com quebra de linha (marcadores em linhas separadas) continua marcado em cada linha."""
    if not texto:
        return []
    pedacos: list[tuple[str, str | None]] = []  # (texto, fonte) — fonte None = texto da EVI
    pos = 0
    for m in _EXT_RE.finditer(texto):
        pedacos.append((texto[pos:m.start()], None))
        pedacos.append((m.group(2), m.group(1)))
        pos = m.end()
    pedacos.append((texto[pos:], None))
    linhas: list[list[Any]] = [[]]
    for trecho, fonte in pedacos:
        for i, parte in enumerate(trecho.split("\n")):
            if i:
                linhas.append([])
            if not parte:
                continue
            if fonte is None:
                linhas[-1].append(escape(parte))
            else:
                linhas[-1].append(Markup('<span class="externo" title="conteúdo de terceiros ({})">{}</span>')
                                  .format(fonte, parte))
    out = [Markup("").join(ln) for ln in linhas]
    return [ln for ln in out if str(ln).strip()][:maximo]


def _horas(h: int) -> str:
    if h < 24:
        return f"{h} h"
    d, r = divmod(h, 24)
    return f"{d} d" + (f" {r} h" if r else "")


class Painel:
    def __init__(self, cfg: Config, monitor: Monitor, controle: Controle, token: str | None = None):
        self.cfg = cfg
        self.monitor = monitor
        self.controle = controle
        self.token = token or secrets.token_urlsafe(32)
        self._nonces: dict[str, tuple[Any, float]] = {}
        self._lock = threading.Lock()
        self.env = Environment(loader=FileSystemLoader(str(AQUI / "templates")), autoescape=True,
                               trim_blocks=True, lstrip_blocks=True)
        self.env.filters["externo"] = marcar_externo
        self.env.filters["linhas_externo"] = linhas_externo
        self.env.filters["horas"] = _horas
        self.env.globals["marca"] = marca.svg

    # ------------------------------------------------------------ tema (escolha salva no painel)

    @property
    def _arquivo_tema(self) -> Path:
        return self.cfg.logs_dir / "tema.txt"

    def tema(self) -> str:
        try:
            valor = self._arquivo_tema.read_text(encoding="utf-8").strip()
        except OSError:
            return "auto"
        return valor if valor in TEMAS else "auto"

    def salvar_tema(self, valor: str) -> bool:
        if valor not in TEMAS:
            return False
        self.cfg.logs_dir.mkdir(parents=True, exist_ok=True)
        self._arquivo_tema.write_text(valor, encoding="utf-8")
        return True

    # ------------------------------------------------------------ contexto dos blocos

    def ctx(self, nome: str) -> dict:
        r = self.monitor.resumo()
        cfg = self.cfg
        base: dict[str, Any] = {"nome": nome, "titulo": TITULOS[nome], "r": r}
        if nome in ("evi", "pc"):
            base["hab"] = self.controle.habilitadas(r.modo_jogo is not None)
            base["andamento"] = r.em_andamento
            base["ultima"] = r.ultima
        if nome == "evi":
            base["texto_evi"] = r.texto_evi()
            base["rotulo"] = r.rotulo
            base["api_tools"] = leitores.api_tools(cfg, 10)
        elif nome == "hoje":
            h = self.monitor.hoje
            if r.modo_jogo is not None:
                base["fora"] = texto_pausada(r.modo_jogo)
            elif r.saude is None and r.saude_consultada:
                base["fora"] = "EVI não respondeu"
            elif r.saude is None:
                base["fora"] = "verificando…"
            base["h"] = h
            base["atualizado"] = leitores.fmt_hora(h.atualizado) if h.atualizado else None
        elif nome == "dia":
            base["hoje"] = leitores.hoje().strftime("%d/%m/%Y")
            base["tarefas"] = leitores.dia(cfg)
        elif nome == "missoes":
            base["missoes"] = leitores.missoes(cfg)
        elif nome == "notificacoes":
            base["notificacoes"] = leitores.notificacoes(cfg, 20)
        elif nome == "pc":
            base["texto_mj"] = texto_modo_jogo(r.modo_jogo)
            base["monitor"] = leitores.fmt_hora(leitores.monitor(cfg))
            base["eventos"] = leitores.eventos(cfg, 10)
        elif nome == "melhorias":
            base["propostas"] = leitores.propostas(cfg)
        return base

    def bloco(self, nome: str) -> str:
        return self.env.get_template(f"bloco_{nome}.html").render(**self.ctx(nome))

    def pagina(self) -> str:
        blocos = [{"nome": n, "url": f"/bloco/{n}", "intervalo": INTERVALOS[n],
                   "html": Markup(self.bloco(n))} for n in BLOCOS]
        return self.env.get_template("index.html").render(blocos=blocos, token=self.token, tema=self.tema())

    def pagina_missao(self, mid: str) -> str | None:
        dados = leitores.missao_docs(self.cfg, mid)
        if dados is None:
            return None
        return self.env.get_template("missao.html").render(m=dados, tema=self.tema())

    # ------------------------------------------------------------ nonces de confirmação

    def guardar(self, pedido: Any) -> str:
        nonce = secrets.token_urlsafe(24)
        agora = time.monotonic()
        with self._lock:
            self._nonces = {k: v for k, v in self._nonces.items() if v[1] > agora}
            self._nonces[nonce] = (pedido, agora + NONCE_VIDA)
        return nonce

    def tirar(self, nonce: str) -> Any | None:
        with self._lock:
            item = self._nonces.pop(nonce, None) if isinstance(nonce, str) else None
        if item is None or item[1] < time.monotonic():
            return None
        return item[0]

    def fragmento(self, nome: str, **ctx) -> str:
        return self.env.get_template(nome).render(**ctx)


def criar_app(painel: Painel) -> FastAPI:
    cfg = painel.cfg
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=str(AQUI / "static")), name="static")

    @app.middleware("http")
    async def protecoes(request: Request, call_next):
        host = request.headers.get("host", "")
        if host not in cfg.hosts_validos:
            return PlainTextResponse("Host inválido", status_code=400)
        caminho = request.url.path
        if request.method not in ("GET", "HEAD") and (caminho.startswith("/acao/") or caminho == "/tema"):
            # Os únicos POST que existem são os de controle e o do tema; o resto cai no 405 do roteador.
            origem = request.headers.get("origin", "")
            token = request.headers.get("x-painel-token", "")
            if origem != cfg.origem or not hmac.compare_digest(token.encode(), painel.token.encode()):
                return PlainTextResponse("proibido", status_code=403)
        resp: Response = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/", response_class=HTMLResponse)
    def raiz():
        return painel.pagina()

    @app.get("/bloco/{nome}", response_class=HTMLResponse)
    def bloco(nome: str, request: Request, atualizar: int = 0):
        if nome not in BLOCOS:
            return PlainTextResponse("bloco desconhecido", status_code=404)
        if nome == "hoje" and atualizar:
            # "atualizar" chama a EVI: só com o token da página (e no máximo 1 vez a cada 5 s).
            token = request.headers.get("x-painel-token", "")
            if not hmac.compare_digest(token.encode(), painel.token.encode()):
                return PlainTextResponse("proibido", status_code=403)
            painel.monitor.atualizar_hoje(forcar=True)
        return painel.bloco(nome)

    @app.get("/missao/{mid}", response_class=HTMLResponse)
    def missao(mid: str):
        html = painel.pagina_missao(mid)
        if html is None:
            return PlainTextResponse("missão não encontrada", status_code=404)
        return html

    @app.post("/tema")
    async def tema(request: Request):
        try:
            corpo = await request.json()
        except ValueError:
            corpo = None
        valor = corpo.get("tema") if isinstance(corpo, dict) else None
        if not isinstance(valor, str) or not painel.salvar_tema(valor):
            return PlainTextResponse("tema inválido", status_code=400)
        return Response(status_code=204)

    @app.post("/acao/{acao}/preparar", response_class=HTMLResponse)
    def preparar(acao: str):
        try:
            pedido = painel.controle.pedir(acao)
        except Recusa as exc:
            return HTMLResponse(painel.fragmento("aviso.html", msg=exc.msg), status_code=exc.codigo)
        nonce = painel.guardar(pedido)
        return painel.fragmento("confirmacao.html", p=pedido, nonce=nonce)

    @app.post("/acao/confirmar", response_class=HTMLResponse)
    async def confirmar(request: Request):
        try:
            corpo = await request.json()
        except ValueError:
            corpo = None
        nonce = corpo.get("nonce") if isinstance(corpo, dict) else None
        pedido = painel.tirar(nonce) if nonce else None
        if pedido is None:
            return HTMLResponse(painel.fragmento(
                "aviso.html", msg="confirmação inválida ou vencida: nada rodou"), status_code=400)
        try:
            # executar() pode reavaliar o docker (até alguns segundos): fora do loop de eventos
            await anyio.to_thread.run_sync(painel.controle.executar, pedido)
        except Recusa as exc:
            return HTMLResponse(painel.fragmento("aviso.html", msg=exc.msg), status_code=exc.codigo)
        return painel.fragmento("aviso.html", msg=f"{pedido.rotulo}: em andamento")

    return app
