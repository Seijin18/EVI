"""Configuração do painel, lida de variáveis de ambiente (com os padrões do PC do operador)."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo

RAIZ = Path(__file__).resolve().parent.parent
FUSO = ZoneInfo("America/Sao_Paulo")

DOCKER_PADRAO = r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
ORQ_PADRAO = r"C:\Projetos\orquestrador"
EVI_PADRAO = r"C:\Projetos\EVI"


def _num(env: Mapping[str, str], nome: str, padrao: float) -> float:
    try:
        valor = float(env.get(nome, padrao))
    except (TypeError, ValueError):
        return padrao
    return valor if valor > 0 else padrao


@dataclass(frozen=True)
class Config:
    porta: int
    orq_dir: Path
    evi_dir: Path
    env_file: Path
    docker: Path
    modo_jogo: Path
    logs_dir: Path
    ferramentas_hoje: bool = True
    # tempos (os testes reduzem por variável)
    restart_timeout: float = 180.0
    modo_jogo_timeout: float = 900.0  # o volta leva até ~7 min
    saude_espera: float = 180.0
    saude_intervalo: float = 5.0
    ttl_rapido: float = 30.0
    ttl_hoje: float = 300.0

    @property
    def origem(self) -> str:
        return f"http://127.0.0.1:{self.porta}"

    @property
    def hosts_validos(self) -> set[str]:
        return {f"127.0.0.1:{self.porta}", f"localhost:{self.porta}"}

    @property
    def modo_jogo_json(self) -> Path:
        return self.orq_dir / "pc" / "estado" / "modo-jogo.json"

    def docker_cmd(self) -> list[str]:
        """Prefixo do comando docker. Um stub .py (testes) roda com o próprio Python."""
        if self.docker.suffix.lower() == ".py":
            return [sys.executable, str(self.docker)]
        return [str(self.docker)]

    @classmethod
    def do_ambiente(cls, env: Mapping[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        orq = Path(env.get("PAINEL_ORQ_DIR") or ORQ_PADRAO)
        evi = Path(env.get("PAINEL_EVI_DIR") or EVI_PADRAO)
        try:
            porta = int(env.get("PAINEL_PORTA") or 8090)
        except ValueError:
            porta = 8090
        if not 1024 <= porta <= 65535:
            porta = 8090
        return cls(
            porta=porta,
            orq_dir=orq,
            evi_dir=evi,
            env_file=Path(env.get("EVI_ENV_FILE") or (evi / ".env")),
            docker=Path(env.get("PAINEL_DOCKER") or DOCKER_PADRAO),
            modo_jogo=Path(env.get("PAINEL_MODO_JOGO") or (orq / "pc" / "modo-jogo.ps1")),
            logs_dir=Path(env.get("PAINEL_LOGS_DIR") or (RAIZ / "logs")),
            ferramentas_hoje=(env.get("PAINEL_HOJE_FERRAMENTAS", "1") != "0"),
            restart_timeout=_num(env, "PAINEL_RESTART_TIMEOUT", 180.0),
            modo_jogo_timeout=_num(env, "PAINEL_MODO_JOGO_TIMEOUT", 900.0),
            saude_espera=_num(env, "PAINEL_SAUDE_ESPERA", 180.0),
            saude_intervalo=_num(env, "PAINEL_SAUDE_INTERVALO", 5.0),
        )
