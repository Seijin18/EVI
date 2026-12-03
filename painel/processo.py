"""Processos filhos: ambiente limpo, sem janela de console e sobrevivendo ao painel."""

from __future__ import annotations

import os
import subprocess
from typing import IO

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

# Nada do .env da EVI vai para o filho (o painel nem põe essas variáveis em os.environ,
# mas se o operador as tiver no ambiente, elas saem aqui).
_FORA = ("EVI_API_KEY", "EVI_API_URL")


def ambiente_filho(base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    for nome in list(env):
        if nome.upper() in _FORA or "API_KEY" in nome.upper():
            env.pop(nome, None)
    return env


def flags_sem_janela() -> int:
    return CREATE_NO_WINDOW if os.name == "nt" else 0


def iniciar(cmd: list[str], *, cwd: str | None, saida: IO | int) -> subprocess.Popen:
    """Popen sem console, num grupo próprio; tenta sair do job do pai para continuar vivo
    se o painel fechar (o 'Sair' não mata o filho)."""
    base = flags_sem_janela() | (CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
    tentativas = [base | CREATE_BREAKAWAY_FROM_JOB, base] if os.name == "nt" else [0]
    erro: OSError | None = None
    for flags in tentativas:
        try:
            return subprocess.Popen(
                cmd, cwd=cwd, env=ambiente_filho(), stdin=subprocess.DEVNULL,
                stdout=saida, stderr=subprocess.STDOUT, creationflags=flags,
            )
        except OSError as exc:  # breakaway negado pelo job: tenta sem
            erro = exc
    assert erro is not None
    raise erro


def encerrar_arvore(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                       creationflags=flags_sem_janela(), stdin=subprocess.DEVNULL)
    try:
        proc.kill()
    except OSError:
        pass
