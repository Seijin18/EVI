"""Chamadas de leitura ao docker: só `info` e `ps` (o `compose restart` fica em controle.py)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

from .config import Config
from .processo import ambiente_filho, flags_sem_janela

FILTRO_PROJETO = "label=com.docker.compose.project=evi"
FORMATO_PS = '{{.Names}}\t{{.State}}\t{{.Status}}\t{{.Label "com.docker.compose.service"}}'


@dataclass
class Container:
    nome: str
    estado: str
    status: str
    servico: str


class Docker:
    def __init__(self, cfg: Config, timeout: float = 10.0):
        self.cfg = cfg
        self.timeout = timeout
        self.chamadas: list[str] = []  # para os testes de ritmo

    def _rodar(self, *args: str) -> subprocess.CompletedProcess | None:
        self.chamadas.append(args[0])
        try:
            return subprocess.run(
                [*self.cfg.docker_cmd(), *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=self.timeout, env=ambiente_filho(), creationflags=flags_sem_janela(),
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    def info(self) -> bool:
        r = self._rodar("info")
        return r is not None and r.returncode == 0

    def ps(self) -> list[Container] | None:
        """Containers do projeto evi (todos, com o estado), ou None se o ps falhou."""
        r = self._rodar("ps", "-a", "--filter", FILTRO_PROJETO, "--format", FORMATO_PS)
        if r is None or r.returncode != 0:
            return None
        out = []
        for linha in r.stdout.splitlines():
            partes = linha.split("\t")
            if len(partes) < 4:
                continue
            out.append(Container(*(p.strip()[:80] for p in partes[:4])))
        return out


def api_rodando(containers: list[Container] | None) -> bool:
    """Equivale a `docker ps --filter <projeto evi> --filter <serviço agent-api> --filter
    status=running` devolver uma linha."""
    return any(c.servico == "agent-api" and c.estado == "running" for c in containers or [])
