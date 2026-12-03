"""Fixtures: tudo aponta para pastas temporárias, EVI falsa, docker falso e script falso.

Nenhum teste toca o modo-jogo.ps1 real, o docker real, a EVI real ou o .env real.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from falsos.evi_falsa import EviFalsa  # noqa: E402
from painel import leitores  # noqa: E402
from painel.config import Config  # noqa: E402
from painel.controle import Controle  # noqa: E402
from painel.monitor import Monitor  # noqa: E402
from painel.web import Painel, criar_app  # noqa: E402

FALSOS = Path(__file__).resolve().parent / "falsos"
CHAVE = "chave-falsa-NAO-USAR-9f8e7d6c5b"
PS_RODANDO = "evi-agent-api-1\trunning\tUp 5 minutes (healthy)\tagent-api\nevi-postgres-1\trunning\tUp 5 minutes\tpostgres\n"
PS_PARADO = "evi-agent-api-1\texited\tExited (0) 1 minute ago\tagent-api\nevi-postgres-1\trunning\tUp 5 minutes\tpostgres\n"


@pytest.fixture(autouse=True)
def isolar(monkeypatch, tmp_path):
    """Mesmo que algum código leia os.environ, nada aponta para os caminhos reais."""
    for nome in ("EVI_API_KEY", "EVI_API_URL", "EVI_ENV_FILE", "PAINEL_DOCKER", "PAINEL_MODO_JOGO"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setenv("PAINEL_ORQ_DIR", str(tmp_path / "orq"))
    monkeypatch.setenv("PAINEL_EVI_DIR", str(tmp_path / "evi"))
    monkeypatch.setenv("PAINEL_DOCKER", str(FALSOS / "docker_falso.py"))
    monkeypatch.setenv("PAINEL_MODO_JOGO", str(tmp_path / "script" / "modo-jogo.ps1"))
    monkeypatch.setenv("PAINEL_LOGS_DIR", str(tmp_path / "logs"))


@pytest.fixture
def evi_falsa():
    e = EviFalsa()
    yield e
    e.fechar()


def _escrever(caminho: Path, texto: str, bom: bool = False) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(texto, encoding="utf-8-sig" if bom else "utf-8")


def montar_arquivos(orq: Path, evi: Path) -> None:
    hoje = leitores.hoje().isoformat()
    _escrever(orq / "dias" / f"{hoje}.md", f"""# Dia {hoje}

## Tarefas

### #1 Corrigir o build
- **Projeto:** `C:\\Projetos\\x`
- **Status:** rodando
- **Precisa de você:** —

### #2 Revisar PR <b>grande</b>
- **Status:** esperando-você
- **Precisa de você:** aprovar o merge

## Linha do tempo
""")
    _escrever(orq / "missoes" / "2026-12-01-alfa" / "missao.md", """# Missão alfa
- **Fase:** execução
- **Status:** rodando
- **Spec:** aprovada em 2026-12-01
- **Precisa de você:** —
""")
    _escrever(orq / "missoes" / "2026-12-01-alfa" / "spec.md", "# Spec alfa\n<script>alert(1)</script>\n")
    _escrever(orq / "missoes" / "2026-12-01-alfa" / "plano.md", "# Plano alfa\n")
    _escrever(orq / "missoes" / "2026-12-01-alfa" / "progresso.jsonl",
              '{"ts":"2026-12-01T10:00:00-03:00","etapa":"E1","resultado":"ok","evidencia":"x","avancou":true}\n')
    _escrever(orq / "missoes" / "2026-12-02-beta" / "missao.md", """# Missão beta
- **Fase:** especificação
- **Status:** esperando-você
- **Spec:** rascunho
- **Precisa de você:** responder rodada 2
""")
    _escrever(orq / "melhorias" / "propostas.md", """# Propostas

<!-- Formato:
## P<N> <título> — <status>
-->

## P1 Preparo único do PowerShell — proposta
- x
## P2 Outra coisa — observando
""")
    _escrever(orq / "pc" / "estado" / "monitor.json",
              '{\r\n    "ultimaVerificacao":  "2026-12-03T00:00:05.3650153-03:00"\r\n}\r\n', bom=True)
    _escrever(evi / "logs" / "notify.jsonl", "".join(
        json.dumps({"ts": f"2026-12-0{i}T12:00:00+00:00", "source": "orquestrador", "chars": 10 * i,
                    "delivered": True, "reason": "", "status": 200}) + "\n" for i in range(1, 4)))
    _escrever(evi / "logs" / "api_tools.jsonl", "".join(
        json.dumps({"ts": f"2026-12-01T13:{i:02d}:00+00:00", "route": "/run-task", "status": 200,
                    "ms": i, "tool": "list_tasks"}) + "\n" for i in range(15)))


@pytest.fixture
def amb(tmp_path, evi_falsa, monkeypatch):
    orq, evi = tmp_path / "orq", tmp_path / "evi"
    montar_arquivos(orq, evi)
    _escrever(evi / ".env", f"# .env FALSO\nOUTRA=1\nEVI_API_URL={evi_falsa.url}\nEVI_API_KEY={CHAVE}\n")
    script_dir = tmp_path / "script"
    script_dir.mkdir()
    shutil.copy(FALSOS / "modo-jogo-falso.ps1", script_dir / "modo-jogo.ps1")
    docker_dir = tmp_path / "docker"
    docker_dir.mkdir()
    monkeypatch.setenv("DOCKER_FALSO_DIR", str(docker_dir))
    env = {
        "PAINEL_ORQ_DIR": str(orq), "PAINEL_EVI_DIR": str(evi),
        "PAINEL_DOCKER": str(FALSOS / "docker_falso.py"),
        "PAINEL_MODO_JOGO": str(script_dir / "modo-jogo.ps1"),
        "PAINEL_LOGS_DIR": str(tmp_path / "logs"),
        "PAINEL_RESTART_TIMEOUT": "3", "PAINEL_SAUDE_ESPERA": "1", "PAINEL_SAUDE_INTERVALO": "0.1",
    }

    def docker(info=0, ps=PS_RODANDO, restart=0, dormir_restart=0):
        (docker_dir / "config.json").write_text(json.dumps({
            "info": {"codigo": info},
            "ps": {"saida": ps},
            "compose restart": {"codigo": restart, "dormir": dormir_restart},
        }), encoding="utf-8")

    def chamadas_docker():
        f = docker_dir / "chamadas.jsonl"
        if not f.exists():
            return []
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]

    def args_script():
        f = script_dir / "args.txt"
        return f.read_text(encoding="utf-8-sig").splitlines() if f.exists() else []

    def modo_jogo(ligado=True, total=False):
        f = orq / "pc" / "estado" / "modo-jogo.json"
        if ligado:
            _escrever(f, json.dumps({"desde": "2026-12-03T14:32:10.1234567-03:00", "total": total}), bom=True)
        elif f.exists():
            f.unlink()

    docker()
    return SimpleNamespace(cfg=Config.do_ambiente(env), env=env, orq=orq, evi=evi, evi_falsa=evi_falsa,
                           script_dir=script_dir, docker_dir=docker_dir, docker=docker,
                           chamadas_docker=chamadas_docker, args_script=args_script,
                           modo_jogo=modo_jogo, logs=tmp_path / "logs")


@pytest.fixture
def pilha(amb):
    """Monitor + Controle + Painel + cliente HTTP (Host certo) sobre os falsos."""
    monitor = Monitor(amb.cfg)
    controle = Controle(amb.cfg, monitor)
    painel = Painel(amb.cfg, monitor, controle, token="token-de-teste")
    cliente = TestClient(criar_app(painel), base_url="http://127.0.0.1:8090")
    return SimpleNamespace(monitor=monitor, controle=controle, painel=painel, cliente=cliente,
                           cabecalhos={"Origin": "http://127.0.0.1:8090", "X-Painel-Token": "token-de-teste"})
