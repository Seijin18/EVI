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
# Duas colunas que empilham sozinhas: numa grade, cada linha teria a altura do bloco mais alto e
# sobraria espaço vazio ao lado do mais baixo. Em tela estreita volta a uma coluna na ordem de BLOCOS.
COLUNAS = (("evi", "dia", "notificacoes", "melhorias"), ("hoje", "missoes", "pc"))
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


_MARCADOR_RE = re.compile(r"^\s*•\s+")
_CABECALHO_RE = re.compile(r"^[^•«]+\(\d+\):?\s*$")  # "Próximos eventos (14):", "Tarefas abertas (3)"


def _itens_externo(texto: str | None) -> list[Markup]:
    """Marca os trechos «externo» no texto INTEIRO e só depois quebra em itens.

    Uma quebra de linha no texto da EVI começa um item novo; uma quebra DENTRO de um trecho de
    terceiros continua o mesmo item (com <br>), para um título de evento com duas linhas não
    parecer dois eventos. Cada linha de terceiros continua marcada. O "• " do começo do item sai,
    porque a lista já desenha o marcador."""
    if not texto:
        return []
    pedacos: list[tuple[str, str | None]] = []  # (texto, fonte) — fonte None = texto da EVI
    pos = 0
    for m in _EXT_RE.finditer(texto):
        pedacos.append((texto[pos:m.start()], None))
        pedacos.append((m.group(2), m.group(1)))
        pos = m.end()
    pedacos.append((texto[pos:], None))
    itens: list[list[Any]] = [[]]
    ultimo_externo = False  # o último pedaço do item é de terceiros?
    quebra = False          # houve quebra de linha dentro do trecho de terceiros
    for trecho, fonte in pedacos:
        for i, parte in enumerate(trecho.split("\n")):
            if i:
                if fonte is None:
                    itens.append([])
                    ultimo_externo = quebra = False
                else:
                    quebra = True
            if not parte:
                continue
            if fonte is None:
                if not itens[-1]:  # começo do item
                    parte = _MARCADOR_RE.sub("", parte)
                    if not parte:
                        continue
                itens[-1].append(escape(parte))
                ultimo_externo = quebra = False
            else:
                if quebra and itens[-1]:
                    itens[-1].append(Markup("<br>") if ultimo_externo else Markup(" "))
                itens[-1].append(Markup('<span class="externo" title="conteúdo de terceiros ({})">{}</span>')
                                 .format(fonte, parte))
                ultimo_externo, quebra = True, False
    out = [Markup("").join(item) for item in itens]
    return [ml for ml in out if str(ml).strip()]


def linhas_externo(texto: str | None, maximo: int = 60) -> list[Markup]:
    """Itens do texto com os trechos de terceiros marcados (ver _itens_externo)."""
    return _itens_externo(texto)[:maximo]


def lista_externo(texto: str | None, maximo: int = 8) -> dict:
    """Para as listas do bloco Hoje: cabeçalho da EVI à parte, até `maximo` itens e quantos sobram."""
    itens = _itens_externo(texto)
    cabecalho = None
    if itens and _CABECALHO_RE.match(str(itens[0])):
        cabecalho = Markup(str(itens.pop(0)).rstrip().rstrip(":"))
    return {"cabecalho": cabecalho, "itens": itens[:maximo], "resto": max(0, len(itens) - maximo)}


def maiores(grupos: list, n: int) -> list:
    """Os n grupos (do groupby do Jinja) com mais itens, na ordem original."""
    escolhidos = {id(g) for g in sorted(grupos, key=lambda g: -len(g.list))[:n]}
    return [g for g in grupos if id(g) in escolhidos]


_DATA_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def data_curta(texto: str | None) -> Markup:
    """Escapa e troca AAAA-MM-DD por DD/MM numa caixa que não quebra ("aprovada em 2026-12-11")."""
    return Markup(_DATA_ISO_RE.sub(r'<span class="fixo">\3/\2</span>', str(escape(texto or ""))))


def milhar(n: int | None) -> str:
    return "—" if n is None else f"{n:,}".replace(",", ".")


def duracao_ms(ms: int | None) -> str:
    if ms is None:
        return "—"
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s".replace(".", ",")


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
        self.env.filters["lista_externo"] = lista_externo
        self.env.filters["maiores"] = maiores
        self.env.filters["milhar"] = milhar
        self.env.filters["data_curta"] = data_curta
        self.env.filters["duracao_ms"] = duracao_ms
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
        blocos = {n: {"nome": n, "url": f"/bloco/{n}", "intervalo": INTERVALOS[n], "ordem": i + 1,
                      "html": Markup(self.bloco(n))} for i, n in enumerate(BLOCOS)}
        colunas = [[blocos[n] for n in col] for col in COLUNAS]
        return self.env.get_template("index.html").render(colunas=colunas, token=self.token, tema=self.tema())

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
