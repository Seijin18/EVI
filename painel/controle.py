"""Ações de controle: modo jogo (chama o modo-jogo.ps1) e iniciar/reiniciar a EVI (tabela A–D).

Os únicos comandos que rodam aqui:
- powershell.exe -NoProfile -ExecutionPolicy Bypass -File <modo-jogo.ps1> jogo | jogo -Total | volta
- <docker> compose restart   (na pasta da EVI, sem perfil e sem nome de serviço)

Fluxo: pedir() monta o pedido com o rótulo e o comando (para a confirmação); depois do "Sim",
executar() reavalia o estado e só roda se ele não mudou e se nenhuma outra ação está em andamento.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from . import leitores, processo
from .config import FUSO, Config
from .monitor import ROTULOS, Monitor, checks_com_falha, estado_controle

log = logging.getLogger("painel")

ROTULOS_MJ = {
    "jogo": "Modo jogo (pausar a EVI)",
    "jogo_total": "Modo jogo total (fecha Docker e WSL)",
    "volta": "Voltar do modo jogo",
}
ARGS_MJ = {"jogo": ["jogo"], "jogo_total": ["jogo", "-Total"], "volta": ["volta"]}
ACOES = ("evi", "jogo", "jogo_total", "volta")
ESTADO_MUDOU = "o estado da EVI mudou, tente de novo"
OCUPADO = "outra ação de controle está em andamento"


class Recusa(Exception):
    def __init__(self, msg: str, codigo: int = 409):
        super().__init__(msg)
        self.msg = msg
        self.codigo = codigo


@dataclass(frozen=True)
class Pedido:
    acao: str
    rotulo: str
    estado: str  # o que tem de continuar igual depois do "Sim" (A–D, ou mj-on/mj-off)
    cmd: tuple[str, ...]
    cwd: str | None

    @property
    def comando(self) -> str:
        return subprocess.list2cmdline(list(self.cmd))

    @property
    def reiniciar(self) -> bool:
        return self.acao == "evi" and self.estado == "D"

    def pergunta(self) -> str:
        onde = f"\n(na pasta {self.cwd})" if self.cwd else ""
        extra = ""
        if self.reiniciar:
            extra = "\n\nReinicia todos os serviços da EVI que estão no ar e espera o /health."
        elif self.acao in ("evi", "volta"):
            extra = "\n\nO script religa a EVI, confere a saúde e avisa pelo Telegram."
        elif self.acao in ("jogo", "jogo_total"):
            extra = "\n\nO script para a EVI e avisa pelo Telegram."
        return f"{self.rotulo}\n\nVai rodar:\n{self.comando}{onde}{extra}\n\nConfirma?"


def _agora() -> str:
    return datetime.now(FUSO).strftime("%H:%M")


class Controle:
    def __init__(self, cfg: Config, monitor: Monitor,
                 iniciar: Callable[..., subprocess.Popen] = processo.iniciar,
                 relogio: Callable[[], float] = time.monotonic,
                 dormir: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self.monitor = monitor
        monitor.controle = self
        self._iniciar = iniciar
        self.relogio = relogio
        self.dormir = dormir
        self._lock = threading.Lock()
        self.em_andamento: dict | None = None
        self.ultima: dict | None = None
        self.ao_mudar: list[Callable[[], None]] = []
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ estado

    @property
    def ocupado(self) -> bool:
        return self.em_andamento is not None

    def _modo_jogo(self) -> bool:
        return leitores.modo_jogo(self.cfg) is not None

    def _estado_evi(self, forcar: bool) -> str:
        if self._modo_jogo():
            return "A"
        m = self.monitor
        if forcar:
            m.reavaliar_docker()
        elif m.docker_ok is None:
            m.reavaliar_docker()  # ainda sem leitura do docker (início do painel)
        r = m.resumo()
        return estado_controle(False, r.docker_ok, r.rodando)

    def _estado(self, acao: str, forcar: bool) -> str:
        if acao == "evi":
            return self._estado_evi(forcar)
        return "mj-on" if self._modo_jogo() else "mj-off"

    def habilitadas(self, modo_jogo: bool) -> dict[str, bool]:
        livre = not self.ocupado
        return {
            "evi": livre,
            "jogo": livre and not modo_jogo,
            "jogo_total": livre and not modo_jogo,
            "volta": livre and modo_jogo,
        }

    def _cmd_mj(self, acao: str) -> tuple[str, ...]:
        return ("powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(self.cfg.modo_jogo), *ARGS_MJ[acao])

    def _montar(self, acao: str, estado: str) -> Pedido:
        if acao == "evi":
            if estado == "D":
                return Pedido(acao, ROTULOS["D"], estado,
                              (*self.cfg.docker_cmd(), "compose", "restart"), str(self.cfg.evi_dir))
            return Pedido(acao, ROTULOS[estado], estado, self._cmd_mj("volta"), None)
        return Pedido(acao, ROTULOS_MJ[acao], estado, self._cmd_mj(acao), None)

    # ------------------------------------------------------------ fluxo

    def pedir(self, acao: str) -> Pedido:
        """Monta o pedido para a confirmação. Nada roda aqui."""
        if acao not in ACOES:
            raise Recusa("ação desconhecida", 400)
        if self.ocupado:
            raise Recusa(OCUPADO, 409)
        estado = self._estado(acao, forcar=False)
        if acao in ("jogo", "jogo_total") and estado != "mj-off":
            raise Recusa("o modo jogo já está ligado", 409)
        if acao == "volta" and estado != "mj-on":
            raise Recusa("o modo jogo não está ligado", 409)
        return self._montar(acao, estado)

    def executar(self, pedido: Pedido) -> None:
        """Depois do "Sim": reavalia e, se nada mudou, roda em segundo plano."""
        with self._lock:
            if self.ocupado:
                log.info("recusado %s: %s", pedido.acao, OCUPADO)
                raise Recusa(OCUPADO, 409)
            atual = self._estado(pedido.acao, forcar=True)
            if atual != pedido.estado:
                log.info("recusado %s: estado %s -> %s", pedido.acao, pedido.estado, atual)
                raise Recusa(ESTADO_MUDOU, 409)
            self.em_andamento = {"acao": pedido.acao, "rotulo": pedido.rotulo, "hora": _agora()}
            self._thread = threading.Thread(target=self._rodar, args=(pedido,), daemon=True,
                                            name=f"acao-{pedido.acao}")
            self._thread.start()
        self._avisar()

    def esperar(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _avisar(self) -> None:
        for fn in list(self.ao_mudar):
            try:
                fn()
            except Exception:  # noqa: BLE001 (o ícone não pode derrubar a ação)
                log.exception("aviso de mudança falhou")

    def _rodar(self, pedido: Pedido) -> None:
        log.info("ação %s iniciada: %s%s", pedido.rotulo, pedido.comando,
                 f" (cwd {pedido.cwd})" if pedido.cwd else "")
        ok, resultado = False, "falha: erro inesperado"
        try:
            ok, resultado = self._processo(pedido)
        except Exception:  # noqa: BLE001
            log.exception("ação %s falhou", pedido.acao)
        finally:
            self.ultima = {"acao": pedido.acao, "rotulo": pedido.rotulo, "hora": _agora(),
                           "resultado": resultado, "ok": ok}
            self.em_andamento = None
            log.info("ação %s terminou: %s", pedido.rotulo, resultado)
            self.monitor.invalidar()
            self._avisar()

    def _processo(self, pedido: Pedido) -> tuple[bool, str]:
        self.cfg.logs_dir.mkdir(parents=True, exist_ok=True)
        with open(self.cfg.logs_dir / "acoes.log", "ab") as saida:
            saida.write(f"\n=== {datetime.now(FUSO).isoformat(timespec='seconds')} "
                        f"{pedido.rotulo}: {pedido.comando}\n".encode("utf-8"))
            saida.flush()
            try:
                proc = self._iniciar(list(pedido.cmd), cwd=pedido.cwd, saida=saida)
            except OSError as exc:
                return False, f"falha: não consegui iniciar ({exc.__class__.__name__})"
            if not pedido.reiniciar:
                try:
                    rc = proc.wait(timeout=self.cfg.modo_jogo_timeout)
                except subprocess.TimeoutExpired:
                    # Não mata o script (como no "Sair"): só libera o painel e registra o PID.
                    log.warning("ação %s passou de %.0f s: o painel deixa de esperar; o processo "
                                "continua rodando (pid %s)", pedido.rotulo,
                                self.cfg.modo_jogo_timeout, proc.pid)
                    return False, "falha: tempo esgotado"
                return (True, "ok") if rc == 0 else (False, f"falha: código de saída {rc}")
            try:
                rc = proc.wait(timeout=self.cfg.restart_timeout)
            except subprocess.TimeoutExpired:
                processo.encerrar_arvore(proc)
                return False, "falha: tempo esgotado"
        if rc != 0:
            return False, f"falha: código de saída {rc}"
        return self._esperar_saude()

    def _esperar_saude(self) -> tuple[bool, str]:
        fim = self.relogio() + self.cfg.saude_espera
        ultima = None
        while True:
            s = self.monitor.saude_agora()
            if s is not None:
                ultima = s
                if s["status"] == "ok":
                    return True, "ok"
            if self.relogio() >= fim:
                break
            self.dormir(self.cfg.saude_intervalo)
        if ultima is None:
            return False, "falha: EVI não respondeu"
        falhas = checks_com_falha(ultima) or [ultima["status"]]
        return False, "voltou com problema: " + ", ".join(falhas)
