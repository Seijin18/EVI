"""Cliente da API local da EVI, no padrão do mcp/evi_mcp.py do orquestrador (reimplementado).

- só host loopback (127.0.0.1, localhost, ::1), sem proxy e sem seguir redirecionamento;
- lista fechada de ferramentas de leitura para /run-task;
- a chave nunca aparece em repr, log, erro ou resposta.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
URL_PADRAO = "http://127.0.0.1:8002"
FERRAMENTAS = ("list_calendar_events", "list_tasks", "list_reminders")
MAX_RESPOSTA = 2 * 1024 * 1024
CHECK_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
NUMERO_RE = re.compile(r"^(\+\d{1,3} \d{2} )?•••• \d{4}$")


class EviErro(Exception):
    """Erro sem segredo (nunca contém a chave)."""


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    """Redirecionar repassaria a X-Api-Key para outro host: 3xx vira erro."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirecionamento recusado", headers, fp)


def ler_env(caminho: Path) -> dict[str, str]:
    """Lê só EVI_API_URL, EVI_API_KEY e EVI_PAINEL_KEY do .env, em memória (nada vai para os.environ)."""
    valores: dict[str, str] = {}
    try:
        texto = caminho.read_text(encoding="utf-8-sig")
    except OSError:
        return valores
    for bruta in texto.splitlines():
        linha = bruta.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        chave = chave.strip()
        if chave.startswith("export "):
            chave = chave[7:].strip()
        if chave in ("EVI_API_URL", "EVI_API_KEY", "EVI_PAINEL_KEY"):
            valores[chave] = valor.strip().strip('"').strip("'")
    return valores


def url_local(url: str) -> bool:
    try:
        p = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return p.scheme in ("http", "https") and (p.hostname or "") in LOOPBACK


class Evi:
    def __init__(self, base_url: str, chave: str, abrir=None, timeout: float = 3.0,
                 timeout_ferramenta: float = 60.0, chave_painel: str = ""):
        if not url_local(base_url):
            raise EviErro("EVI_API_URL precisa ser local (127.0.0.1/localhost)")
        self.base = base_url.rstrip("/")
        self._chave = chave or ""
        self._chave_painel = chave_painel or ""
        self.timeout = timeout
        self.timeout_ferramenta = timeout_ferramenta
        self._abrir = abrir or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _SemRedirecionar()
        ).open

    def __repr__(self) -> str:  # nunca mostrar a chave
        return f"Evi(base={self.base!r})"

    @property
    def tem_chave(self) -> bool:
        return bool(self._chave)

    @classmethod
    def do_env(cls, caminho: Path, **kw) -> "Evi":
        env = ler_env(caminho)
        return cls(env.get("EVI_API_URL") or URL_PADRAO, env.get("EVI_API_KEY", ""),
                   chave_painel=env.get("EVI_PAINEL_KEY", ""), **kw)

    def _req(self, metodo: str, caminho: str, corpo: dict | None = None, *, chave: bool,
             timeout: float, painel: bool = False) -> tuple[int, bytes | None]:
        """(status, corpo cru). status 0 = sem resposta."""
        cabecalhos = {"Accept": "application/json, text/plain"}
        if corpo is not None:
            cabecalhos["Content-Type"] = "application/json"
        if chave:
            if not self._chave:
                return -1, None
            cabecalhos["X-Api-Key"] = self._chave
        if painel:
            if not self._chave_painel:
                return -1, None
            cabecalhos["X-Painel-Key"] = self._chave_painel
        req = urllib.request.Request(  # noqa: S310 (esquema e host checados no __init__)
            self.base + caminho,
            data=None if corpo is None else json.dumps(corpo).encode("utf-8"),
            headers=cabecalhos,
            method=metodo,
        )
        try:
            with self._abrir(req, timeout=timeout) as resp:
                dados = resp.read(MAX_RESPOSTA + 1)
                if len(dados) > MAX_RESPOSTA:
                    return 413, None
                return resp.status, dados
        except urllib.error.HTTPError as exc:
            return exc.code, None
        except (urllib.error.URLError, OSError, ValueError):
            return 0, None

    @staticmethod
    def _json(dados: bytes | None) -> Any:
        if dados is None:
            return None
        try:
            return json.loads(dados.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    # ------------------------------------------------------------ rotas

    def health(self) -> dict | None:
        """{status, checks} normalizado, ou None se a EVI não respondeu."""
        status, dados = self._req("GET", "/health", chave=False, timeout=self.timeout)
        corpo = self._json(dados) if status == 200 else None
        if not isinstance(corpo, dict) or corpo.get("status") not in ("ok", "degraded", "down"):
            return None
        checks = {}
        brutos = corpo.get("checks") if isinstance(corpo.get("checks"), dict) else {}
        for nome, c in list(brutos.items())[:20]:
            if not isinstance(nome, str) or not CHECK_RE.match(nome):
                continue
            c = c if isinstance(c, dict) else {}
            detalhe = c.get("detail")
            checks[nome] = {"ok": c.get("ok") is True,
                            "detalhe": str(detalhe)[:80] if detalhe is not None else ""}
        return {"status": corpo["status"], "checks": checks}

    def metrics(self) -> dict | None:
        status, dados = self._req("GET", "/metrics", chave=True, timeout=self.timeout)
        if status != 200 or dados is None:
            return None
        return resumir_metricas(dados.decode("utf-8", errors="replace"))

    def pendentes(self) -> list[dict] | None:
        """Quem espera resposta. Com EVI_PAINEL_KEY, usa a rota só do painel, que traz o nome do
        perfil (texto da própria pessoa) e o número mascarado; sem ela, ou se a rota não existir
        ainda, cai na rota de fatos do orquestrador."""
        status, dados = (-1, None)
        if self._chave_painel:
            status, dados = self._req("GET", "/painel/whatsapp/pending", chave=True, timeout=10.0,
                                      painel=True)
        if status != 200:
            status, dados = self._req("GET", "/whatsapp/pending", chave=True, timeout=10.0)
        corpo = self._json(dados) if status == 200 else None
        itens = corpo.get("items") if isinstance(corpo, dict) else None
        if not isinstance(itens, list):
            return None
        out = []
        for it in itens[:50]:
            if not isinstance(it, dict):
                continue
            ref = it.get("ref")
            if not isinstance(ref, str) or not re.match(r"^c[0-9a-f]{10}$", ref):
                continue
            horas = it.get("ha_horas")
            horas = horas if isinstance(horas, int) and not isinstance(horas, bool) and horas >= 0 else 0
            nome = it.get("contato")
            perfil = it.get("perfil")
            perfil = " ".join(perfil.split())[:40] if isinstance(perfil, str) else ""
            numero = it.get("numero")
            numero = numero if isinstance(numero, str) and NUMERO_RE.match(numero) else None
            out.append({"ref": ref, "contato": nome if isinstance(nome, str) else None,
                        "perfil": perfil or None, "numero": numero, "ha_horas": horas})
        return out

    def ferramenta(self, nome: str, params: dict) -> tuple[int, str]:
        """(status, texto). Só as ferramentas da lista fechada."""
        if nome not in FERRAMENTAS:
            raise EviErro(f"ferramenta fora da lista fechada: {nome[:60]}")
        status, dados = self._req("POST", "/run-task", {"task": nome, "params": params},
                                  chave=True, timeout=self.timeout_ferramenta)
        corpo = self._json(dados) if status == 200 else None
        if status == 200 and not isinstance(corpo, dict):
            return 502, ""
        return status, str(corpo.get("result", "")) if isinstance(corpo, dict) else ""


def resumir_metricas(texto: str) -> dict:
    """Total de requisições, de turnos e latência média, do formato Prometheus."""
    req = turnos = soma = cont = 0.0
    achou = False
    for linha in texto.splitlines():
        if not linha or linha.startswith("#"):
            continue
        m = re.match(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+([-+0-9.eEinfNa]+)", linha)
        if not m:
            continue
        nome, valor = m.group(1), m.group(3)
        try:
            v = float(valor)
        except ValueError:
            continue
        if nome == "evi_http_requests_total":
            req += v
            achou = True
        elif nome == "evi_turns_total":
            turnos += v
            achou = True
        elif nome == "evi_http_request_duration_seconds_sum":
            soma += v
        elif nome == "evi_http_request_duration_seconds_count":
            cont += v
    return {
        "requisicoes": int(req) if achou else None,
        "turnos": int(turnos) if achou else None,
        "latencia_ms": round(soma / cont * 1000) if cont else None,
    }
