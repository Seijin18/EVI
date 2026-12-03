"""Leitores dos arquivos da lista fechada (só leitura).

Lê apenas:
- EVI\\logs\\notify.jsonl e EVI\\logs\\api_tools.jsonl;
- orquestrador\\dias\\<AAAA-MM-DD>.md;
- orquestrador\\missoes\\*\\ (missao.md, spec.md, plano.md, perguntas.md, progresso.jsonl);
- orquestrador\\pc\\estado\\ (monitor.json, modo-jogo.json, eventos.csv);
- orquestrador\\melhorias\\propostas.md.

Os JSON do orquestrador são gravados com BOM: tudo é lido com utf-8-sig.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .config import FUSO, Config

# Lista de proibidos: nada com estes nomes é aberto, mesmo por engano de caminho.
PROIBIDOS = ("evolution_webhook.jsonl", "telegram.jsonl", "EVI_WORKSPACE", "evi-leitor", ".env")

DOCS_MISSAO = ("spec.md", "plano.md", "perguntas.md")
MISSAO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")
_MAX_ARQUIVO = 2 * 1024 * 1024
_TAIL = 512 * 1024


class ArquivoProibido(Exception):
    pass


def permitido(caminho: Path, cfg: Config | None = None) -> bool:
    partes = [p.lower() for p in caminho.parts]
    if any(nome.lower() in partes for nome in PROIBIDOS):
        return False
    if cfg is not None:
        try:
            rel = caminho.resolve().relative_to(cfg.evi_dir.resolve())
        except (ValueError, OSError):
            return True
        # Da pasta da EVI, só os dois logs da lista fechada.
        return rel.as_posix().lower() in ("logs/notify.jsonl", "logs/api_tools.jsonl")
    return True


def limpar(texto: Any, maximo: int = 200) -> str:
    if texto is None:
        return ""
    s = _CTRL_RE.sub("", str(texto).replace("\r", " ").replace("\n", " ")).strip()
    return s if len(s) <= maximo else s[: maximo - 1] + "…"


def _ler_texto(caminho: Path, cfg: Config | None = None) -> str | None:
    if not permitido(caminho, cfg):
        raise ArquivoProibido(str(caminho.name))
    try:
        with caminho.open("rb") as fh:
            dados = fh.read(_MAX_ARQUIVO)
    except OSError:
        return None
    return dados.decode("utf-8-sig", errors="replace")


def _ler_cauda(caminho: Path, cfg: Config | None = None) -> list[str]:
    """Últimas linhas de um .jsonl (lê só o fim do arquivo)."""
    if not permitido(caminho, cfg):
        raise ArquivoProibido(str(caminho.name))
    try:
        with caminho.open("rb") as fh:
            fh.seek(0, io.SEEK_END)
            tamanho = fh.tell()
            fh.seek(max(0, tamanho - _TAIL))
            dados = fh.read()
    except OSError:
        return []
    linhas = dados.decode("utf-8-sig", errors="replace").splitlines()
    if tamanho > _TAIL and linhas:
        linhas = linhas[1:]  # a 1ª pode estar cortada
    return [ln for ln in linhas if ln.strip()]


def _jsonl(caminho: Path, n: int, cfg: Config | None = None) -> list[dict]:
    out = []
    for ln in _ler_cauda(caminho, cfg)[-n:]:
        try:
            obj = json.loads(ln)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def parse_ts(valor: Any) -> datetime | None:
    """ISO 8601 com até 7 casas (PowerShell 'o') ou 'Z'; devolve no fuso de São Paulo."""
    if not isinstance(valor, str) or not valor.strip():
        return None
    s = valor.strip().replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=FUSO)
    return dt.astimezone(FUSO)


def fmt_hora(dt: datetime | None, com_data: bool = True) -> str:
    if dt is None:
        return "—"
    return dt.strftime("%d/%m %H:%M" if com_data else "%H:%M")


def hoje() -> date:
    return datetime.now(timezone.utc).astimezone(FUSO).date()


# ---------------------------------------------------------------- EVI\logs


def notificacoes(cfg: Config, n: int = 20) -> list[dict]:
    out = []
    for obj in _jsonl(cfg.evi_dir / "logs" / "notify.jsonl", n, cfg):
        chars = obj.get("chars")
        status = obj.get("status")
        out.append({
            "hora": fmt_hora(parse_ts(obj.get("ts"))),
            "origem": limpar(obj.get("source"), 40) or "—",
            "chars": chars if isinstance(chars, int) and not isinstance(chars, bool) else "—",
            "entregue": "sim" if obj.get("delivered") is True else "não",
            "status": status if isinstance(status, int) and not isinstance(status, bool) else "—",
        })
    out.reverse()  # mais recente primeiro
    return out


def api_tools(cfg: Config, n: int = 10) -> list[dict]:
    out = []
    for obj in _jsonl(cfg.evi_dir / "logs" / "api_tools.jsonl", n, cfg):
        status, ms = obj.get("status"), obj.get("ms")
        out.append({
            "hora": fmt_hora(parse_ts(obj.get("ts"))),
            "rota": limpar(obj.get("route"), 40) or "—",
            "status": status if isinstance(status, int) and not isinstance(status, bool) else "—",
            "ms": ms if isinstance(ms, int) and not isinstance(ms, bool) else "—",
        })
    out.reverse()
    return out


# ---------------------------------------------------------------- orquestrador


def _campo(texto: str, nome: str) -> str:
    m = re.search(r"^\s*-\s*\*\*" + re.escape(nome) + r":\*\*\s*(.*)$", texto, re.M)
    return m.group(1).strip() if m else ""


def _precisa(valor: str) -> bool:
    v = valor.strip().strip("`").strip()
    return v not in ("", "—", "-", "–", "nada", "nenhum", "não")


def dia(cfg: Config, quando: date | None = None) -> list[dict] | None:
    """Tarefas de dias/<hoje>.md, ou None se não há registro hoje."""
    quando = quando or hoje()
    texto = _ler_texto(cfg.orq_dir / "dias" / f"{quando.isoformat()}.md", cfg)
    if texto is None:
        return None
    tarefas = []
    partes = re.split(r"^###\s+", texto, flags=re.M)[1:]
    for parte in partes:
        cab, _, corpo = parte.partition("\n")
        m = re.match(r"#?(\d+)\s+(.*)$", cab.strip())
        if not m:
            continue
        corpo = re.split(r"^##\s", corpo, maxsplit=1, flags=re.M)[0]
        precisa = _campo(corpo, "Precisa de você")
        status = _campo(corpo, "Status")
        tarefas.append({
            "num": int(m.group(1)),
            "titulo": limpar(m.group(2), 120),
            "status": limpar(status, 40) or "—",
            "precisa": limpar(precisa, 120) if _precisa(precisa) else "",
        })
    return tarefas


def _ids_missoes(cfg: Config) -> list[str]:
    base = cfg.orq_dir / "missoes"
    try:
        return sorted(p.name for p in base.iterdir() if p.is_dir() and MISSAO_ID_RE.match(p.name))
    except OSError:
        return []


def missoes(cfg: Config) -> list[dict]:
    out = []
    for mid in _ids_missoes(cfg):
        texto = _ler_texto(cfg.orq_dir / "missoes" / mid / "missao.md", cfg) or ""
        status = _campo(texto, "Status")
        precisa = _campo(texto, "Precisa de você")
        precisa_voce = _precisa(precisa) or status.lower().startswith("esperando")
        out.append({
            "id": mid,
            "fase": limpar(_campo(texto, "Fase"), 40) or "—",
            "status": limpar(status, 80) or "—",
            "spec": limpar(_campo(texto, "Spec"), 60) or "—",
            "precisa": (limpar(precisa, 120) if _precisa(precisa) else "") or ("sim" if precisa_voce else ""),
            "precisa_voce": precisa_voce,
        })
    return out


def missoes_precisam(cfg: Config) -> int:
    return sum(1 for m in missoes(cfg) if m["precisa_voce"])


def missao_docs(cfg: Config, mid: str) -> dict | None:
    if not MISSAO_ID_RE.match(mid or "") or mid not in _ids_missoes(cfg):
        return None
    pasta = cfg.orq_dir / "missoes" / mid
    docs = {nome: _ler_texto(pasta / nome, cfg) for nome in DOCS_MISSAO}
    progresso = []
    for obj in _jsonl(pasta / "progresso.jsonl", 10, cfg):
        progresso.append({
            "hora": fmt_hora(parse_ts(obj.get("ts"))),
            "etapa": limpar(obj.get("etapa"), 20),
            "resultado": limpar(obj.get("resultado"), 200),
            "avancou": "sim" if obj.get("avancou") is True else "não",
        })
    return {"id": mid, "docs": docs, "progresso": progresso}


def propostas(cfg: Config) -> list[dict]:
    texto = _ler_texto(cfg.orq_dir / "melhorias" / "propostas.md", cfg) or ""
    out = []
    for m in re.finditer(r"^##\s+P(\d+)\s+(.+?)\s+[—–-]\s+([^\n]+?)\s*$", texto, re.M):
        out.append({"num": int(m.group(1)), "titulo": limpar(m.group(2), 120),
                    "status": limpar(m.group(3), 30)})
    return out


def _json(caminho: Path, cfg: Config | None) -> dict | None:
    texto = _ler_texto(caminho, cfg)
    if texto is None:
        return None
    try:
        obj = json.loads(texto)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def monitor(cfg: Config) -> datetime | None:
    obj = _json(cfg.orq_dir / "pc" / "estado" / "monitor.json", cfg)
    return parse_ts(obj.get("ultimaVerificacao")) if obj else None


def modo_jogo(cfg: Config) -> dict | None:
    """None quando o modo jogo está desligado (o arquivo só existe com ele ligado)."""
    caminho = cfg.modo_jogo_json
    if not caminho.exists():
        return None
    obj = _json(caminho, cfg) or {}
    return {"desde": parse_ts(obj.get("desde")), "total": obj.get("total") is True}


def eventos(cfg: Config, n: int = 10) -> list[dict]:
    texto = _ler_texto(cfg.orq_dir / "pc" / "estado" / "eventos.csv", cfg)
    if not texto:
        return []
    linhas = list(csv.DictReader(io.StringIO(texto), delimiter=";"))
    out = [{"quando": limpar(r.get("quando"), 20), "evento": limpar(r.get("evento"), 120),
            "ram": limpar(r.get("ram"), 40)} for r in linhas[-n:]]
    out.reverse()
    return out
