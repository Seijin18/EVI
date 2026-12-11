"""Processo do painel: servidor em 127.0.0.1, ícone na bandeja e janela própria.

Ao subir, o painel só lê: nenhuma ação de controle roda sem clique e confirmação do operador.
"""

from __future__ import annotations

import ctypes
import logging
import os
import socket
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import Config

log = logging.getLogger("painel")
ERROR_ALREADY_EXISTS = 183
_mutex = None
# Partes do processo em execução (diagnóstico: permite acionar os mesmos callbacks do menu).
ATUAL: dict = {}


def instancia_unica() -> bool:
    """Mutex nomeado por usuário (qualquer porta): uma 2ª instância encerra sem criar ícone."""
    global _mutex
    if os.name != "nt":
        return True
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    _mutex = k32.CreateMutexW(None, False, "Local\\EviPainel")
    return bool(_mutex) and k32.GetLastError() != ERROR_ALREADY_EXISTS


def porta_livre(porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", porta))
        except OSError:
            return False
    return True


def configurar_log(cfg: Config) -> None:
    cfg.logs_dir.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(cfg.logs_dir / "painel.log", maxBytes=1_000_000, backupCount=3,
                            encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    raiz = logging.getLogger()
    raiz.handlers[:] = [h]
    raiz.setLevel(logging.INFO)
    for nome in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(nome).handlers[:] = []
        logging.getLogger(nome).propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def _laco(fn, intervalo: float, parar: threading.Event) -> None:
    while not parar.is_set():
        try:
            fn()
        except Exception:  # noqa: BLE001
            log.exception("falha no laço de atualização")
        parar.wait(intervalo)


APP_ID = "EVI.PainelLocal"


def _id_proprio_na_barra() -> None:
    """Sem um AppUserModelID próprio, o Windows agrupa a janela com o pythonw e mostra o ícone dele."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # noqa: BLE001
        log.exception("não deu para definir o AppUserModelID")


def _icone_janela(pasta: Path) -> Path | None:
    """Gera o .ico da janela (o contorno dourado da marca) a cada início, na pasta de logs."""
    from .marca import salvar_ico

    caminho = pasta / "evi.ico"
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        salvar_ico(caminho)
        return caminho
    except Exception:  # noqa: BLE001
        log.exception("não deu para gerar o ícone da janela")
        return None


def main() -> int:
    # pythonw não tem console: stdout/stderr None quebram bibliotecas que escrevem neles.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

    cfg = Config.do_ambiente()
    configurar_log(cfg)
    if not instancia_unica():
        log.info("já existe um painel rodando (porta %s): esta instância encerra", cfg.porta)
        return 0
    if not porta_livre(cfg.porta):
        log.error("a porta %s está em uso: o painel não sobe", cfg.porta)
        return 1

    import uvicorn

    _id_proprio_na_barra()
    from .bandeja import Bandeja
    from .controle import Controle
    from .janela import Janela
    from .monitor import Monitor
    from .web import Painel, criar_app

    monitor = Monitor(cfg)
    controle = Controle(cfg, monitor)
    painel = Painel(cfg, monitor, controle)
    app = criar_app(painel)
    servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg.porta, log_config=None,
                                             access_log=False, lifespan="off", workers=1))
    t_srv = threading.Thread(target=servidor.run, name="servidor", daemon=True)
    t_srv.start()
    for _ in range(100):
        if servidor.started:
            break
        time.sleep(0.05)
    log.info("painel no ar em %s (pid %s)", cfg.origem, os.getpid())

    parar = threading.Event()
    janela = Janela(cfg.origem + "/", icone=_icone_janela(cfg.logs_dir))
    estado = {"saindo": False}

    def sair() -> None:
        if estado["saindo"]:
            return
        estado["saindo"] = True
        log.info("saindo pelo menu")
        parar.set()
        bandeja.parar()
        janela.destruir()

    bandeja = Bandeja(monitor, controle, abrir=janela.mostrar, sair=sair)
    bandeja.criar()
    ATUAL.update(bandeja=bandeja, janela=janela, controle=controle, monitor=monitor)
    threading.Thread(target=bandeja.rodar, name="bandeja", daemon=True).start()

    def laco_rapido() -> None:
        monitor.atualizar_rapido()
        bandeja.atualizar()

    threading.Thread(target=_laco, args=(laco_rapido, 1.0, parar), name="rapido", daemon=True).start()
    threading.Thread(target=_laco, args=(monitor.atualizar_hoje, 5.0, parar), name="hoje",
                     daemon=True).start()

    try:
        janela.rodar()  # bloqueia até o "Sair"
    finally:
        parar.set()
        bandeja.parar()
        servidor.should_exit = True
        t_srv.join(timeout=3)
        log.info("painel encerrado")
        logging.shutdown()
    os._exit(0)  # não espera threads de fundo; processos filhos (ação em andamento) seguem vivos


if __name__ == "__main__":
    raise SystemExit(main())
