"""Cache único de estado (ícone e janela usam o mesmo) e o resumo que vira cor, dica e menu.

Ritmo de chamadas:
- /health (e /metrics junto): no máximo uma vez a cada 30 s, fora a espera depois de um reiniciar;
- docker info e docker ps: no máximo uma vez a cada 30 s, fora a reavaliação depois do "Sim";
- cada ferramenta do Hoje e /whatsapp/pending: no máximo uma vez a cada 5 min, fora "Atualizar".
"""

from __future__ import annotations

import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

from . import leitores
from .config import Config
from .docker import Container, Docker, api_rodando
from .evi import Evi, EviErro

ROTULOS = {
    "A": "Iniciar a EVI (sai do modo jogo)",
    "B": "Iniciar a EVI (abre o Docker)",
    "C": "Iniciar a EVI",
    "D": "Reiniciar a EVI",
}
VERDE, AMARELO, VERMELHO = "verde", "amarelo", "vermelho"
MAX_DICA = 127
FORCAR_MIN_S = 5.0


def estado_controle(modo_jogo: bool, docker_ok: bool | None, rodando: bool) -> str:
    """Tabela A–D, avaliada nesta ordem."""
    if modo_jogo:
        return "A"
    if not docker_ok:
        return "B"
    return "D" if rodando else "C"


def checks_com_falha(saude: dict | None) -> list[str]:
    if not saude:
        return []
    return [nome for nome, c in saude.get("checks", {}).items() if not c.get("ok")]


def cor(saude: dict | None) -> str:
    if saude and saude.get("status") == "ok":
        return VERDE
    if saude and saude.get("status") == "degraded":
        return AMARELO
    return VERMELHO


def _desde(mj: dict) -> str:
    return leitores.fmt_hora(mj.get("desde"), com_data=False) if mj.get("desde") else "?"


def texto_modo_jogo(mj: dict | None) -> str:
    if mj is None:
        return "desligado"
    return f"ligado desde {_desde(mj)}" + (" (total)" if mj.get("total") else "")


def texto_pausada(mj: dict) -> str:
    return f"EVI pausada (modo jogo desde {_desde(mj)}" + (", total)" if mj.get("total") else ")")


@dataclass
class Resumo:
    saude: dict | None
    saude_consultada: bool
    metricas: dict | None
    docker_ok: bool | None
    containers: list[Container] | None
    modo_jogo: dict | None
    whatsapp_n: int | None
    agenda_n: int | None
    missoes_n: int
    em_andamento: dict | None = None
    ultima: dict | None = None
    evi_erro: str = ""

    @property
    def rodando(self) -> bool:
        return api_rodando(self.containers)

    @property
    def estado(self) -> str:
        return estado_controle(self.modo_jogo is not None, self.docker_ok, self.rodando)

    @property
    def rotulo(self) -> str:
        return ROTULOS[self.estado]

    @property
    def cor(self) -> str:
        return cor(self.saude)

    @property
    def icone(self) -> str:
        if self.em_andamento:
            return "andamento"
        if self.modo_jogo is not None:
            return "jogo"
        return self.cor

    def texto_evi(self, checks_max: int | None = None) -> str:
        """Estado da EVI em poucas palavras (só estados e nomes de checks, nada de terceiros)."""
        if self.modo_jogo is not None:
            return texto_pausada(self.modo_jogo)
        if self.saude is None:
            if not self.saude_consultada:
                return "verificando…"
            if self.docker_ok is False:
                return "Docker parado"
            return "EVI não respondeu"
        status = self.saude["status"]
        falhas = checks_com_falha(self.saude)
        if checks_max is not None and len(falhas) > checks_max:
            lista = f"{len(falhas)} checks"
        else:
            lista = ", ".join(falhas)
        if status == "ok":
            return "ok"
        if status == "degraded":
            return "⚠ degradada" + (f": {lista}" if falhas else "")
        return "fora do ar" + (f": {lista}" if falhas else "")

    def dica(self) -> str:
        """Até 127 caracteres: estado da EVI, modo jogo, WhatsApp e missões. Sem nomes nem títulos."""
        wa = "?" if self.whatsapp_n is None else str(self.whatsapp_n)
        cauda = [
            f"Modo jogo: {'ligado' if self.modo_jogo else 'desligado'}",
            f"WhatsApp: {wa} esperando",
            f"Missões: {self.missoes_n} precisam de você",
        ]
        if self.em_andamento:
            cauda.append("ação em andamento")
        for checks_max in (None, 3, 0):
            evi = self.texto_evi(checks_max)
            if self.modo_jogo is not None:
                evi = "pausada"
            texto = " · ".join([f"EVI: {evi}", *cauda])
            if len(texto) <= MAX_DICA:
                return texto
        return texto[: MAX_DICA - 1] + "…"

    def linhas_menu(self) -> list[str]:
        wa = "—" if self.whatsapp_n is None else str(self.whatsapp_n)
        ag = "—" if self.agenda_n is None else str(self.agenda_n)
        linhas = [
            f"EVI: {self.texto_evi(4)}",
            f"Modo jogo: {texto_modo_jogo(self.modo_jogo)}",
            f"WhatsApp: {wa} esperando",
            f"Agenda: {ag} eventos hoje",
            f"Missões: {self.missoes_n} precisam de você",
        ]
        if self.em_andamento:
            linhas.append(f"Em andamento: {self.em_andamento['rotulo']} "
                          f"(desde {self.em_andamento['hora']})")
        if self.ultima:
            u = self.ultima
            linhas.append(f"Última ação: {u['rotulo']} às {u['hora']} — {u['resultado']}")
        return linhas


@dataclass
class Hoje:
    atualizado: datetime | None = None
    # Texto inteiro de cada ferramenta (sem as linhas de link): a marca «externo» é aplicada
    # sobre o texto todo na página, antes de quebrar em linhas (o conteúdo de terceiros pode
    # ter quebra de linha, e aí os marcadores ficam em linhas separadas).
    agenda: str | None = None
    agenda_n: int | None = None
    tarefas: str | None = None
    lembretes: str | None = None
    pendentes: list[dict] | None = None
    erros: dict = field(default_factory=dict)


def contar_eventos(texto: str) -> int | None:
    m = re.match(r"\s*Próximos eventos \((\d+)\)", texto)
    if m:
        return int(m.group(1))
    if texto.strip().startswith("Nenhum evento"):
        return 0
    n = sum(1 for ln in texto.splitlines() if ln.startswith("• "))
    return n or None


def sem_links(texto: str) -> str:
    """Tira as linhas só com URL (ex.: link do evento): a página não mostra links."""
    return "\n".join(ln.rstrip() for ln in texto.splitlines()
                     if not re.match(r"^\s*https?://\S*\s*$", ln))


_MOTIVO = {0: "EVI não respondeu", -1: "sem chave da EVI (EVI_API_KEY)", 401: "a EVI recusou a chave",
           404: "ferramenta não registrada na EVI", 500: "a ferramenta falhou dentro da EVI"}


def motivo(status: int) -> str:
    return _MOTIVO.get(status, f"EVI: HTTP {status}")


class Monitor:
    """As consultas (HTTP e docker) rodam FORA do lock; o lock só protege a troca dos valores
    do cache. Assim resumo() (página, ícone, controle) nunca espera uma consulta lenta."""

    def __init__(self, cfg: Config, evi: Evi | None = None, docker: Docker | None = None,
                 relogio: Callable[[], float] = time.monotonic,
                 data_hoje: Callable[[], date] = leitores.hoje):
        self.cfg = cfg
        self.evi_erro = ""
        if evi is None:
            try:
                evi = Evi.do_env(cfg.env_file)
            except EviErro as exc:
                self.evi_erro = str(exc)
        self.evi = evi
        self.docker = docker or Docker(cfg)
        self.relogio = relogio
        self.data_hoje = data_hoje
        self.chamadas: Counter = Counter()
        self._lock = threading.Lock()
        self._lock_hoje = threading.Lock()
        self._atualizando = False
        self.saude: dict | None = None
        self.metricas: dict | None = None
        self._saude_ts: float | None = None
        self._saude_pronta = False
        self.docker_ok: bool | None = None
        self.containers: list[Container] | None = None
        self._docker_ts: float | None = None
        self.hoje = Hoje()
        self._hoje_ts: float | None = None
        self._forcado_ts: float | None = None
        self.controle = None  # ligado depois (em_andamento / última ação)

    # ------------------------------------------------------------ atualização

    def _venceu(self, ts: float | None, ttl: float) -> bool:
        return ts is None or self.relogio() - ts >= ttl

    def _consultar_saude(self) -> dict | None:
        if self.evi is None:
            return None
        self.chamadas["health"] += 1
        return self.evi.health()

    def atualizar_rapido(self, forcar: bool = False) -> None:
        with self._lock:
            if self._atualizando:
                return  # outra thread já está consultando
            fazer_saude = forcar or self._venceu(self._saude_ts, self.cfg.ttl_rapido)
            fazer_docker = forcar or self._venceu(self._docker_ts, self.cfg.ttl_rapido)
            if not (fazer_saude or fazer_docker):
                return
            self._atualizando = True
            agora = self.relogio()
            if fazer_saude:
                self._saude_ts = agora
            if fazer_docker:
                self._docker_ts = agora
        try:
            if fazer_saude:
                saude = self._consultar_saude()
                metricas = None
                if saude is not None and self.evi is not None and self.evi.tem_chave:
                    self.chamadas["metrics"] += 1
                    metricas = self.evi.metrics()
                with self._lock:
                    self.saude, self.metricas, self._saude_pronta = saude, metricas, True
            if fazer_docker:
                self._guardar_docker(*self._ler_docker())
        finally:
            with self._lock:
                self._atualizando = False

    def _ler_docker(self) -> tuple[bool, list[Container] | None]:
        self.chamadas["docker_info"] += 1
        ok = self.docker.info()
        containers = None
        if ok:
            self.chamadas["docker_ps"] += 1
            containers = self.docker.ps()
        return ok, containers

    def _guardar_docker(self, ok: bool, containers: list[Container] | None) -> None:
        with self._lock:
            self.docker_ok, self.containers = ok, containers
            self._docker_ts = self.relogio()

    def reavaliar_docker(self) -> None:
        """Reavaliação depois do "Sim" (fora do limite de 30 s)."""
        self._guardar_docker(*self._ler_docker())

    def saude_agora(self) -> dict | None:
        """Consulta direta, usada só na espera depois de um reiniciar."""
        s = self._consultar_saude()
        with self._lock:
            self.saude, self._saude_ts, self._saude_pronta = s, self.relogio(), True
        return s

    def invalidar(self) -> None:
        with self._lock:
            self._saude_ts = None
            self._docker_ts = None

    def pode_forcar(self) -> bool:
        return self._forcado_ts is None or self.relogio() - self._forcado_ts >= FORCAR_MIN_S

    def _tomar_forca(self) -> bool:
        """Limite dos pedidos de "Atualizar" (menu e página): um a cada FORCAR_MIN_S."""
        with self._lock:
            if not self.pode_forcar():
                return False
            self._forcado_ts = self.relogio()
            return True

    def forcar_atualizacao(self) -> bool:
        """"Atualizar" do menu do ícone: tudo de novo, respeitando o limite mínimo."""
        if not self._tomar_forca():
            return False
        self.atualizar_rapido(forcar=True)
        self._buscar_hoje()
        return True

    def atualizar_hoje(self, forcar: bool = False) -> None:
        if forcar:
            if not self._tomar_forca():
                return
        elif not self._venceu(self._hoje_ts, self.cfg.ttl_hoje):
            return
        self._buscar_hoje()

    def _buscar_hoje(self) -> None:
        if not self._lock_hoje.acquire(blocking=False):
            return
        try:
            if self._saude_ts is None:
                self.atualizar_rapido()
            if self.saude is None or self.evi is None:
                return  # EVI fora: tenta de novo quando ela voltar
            self._hoje_ts = self.relogio()
            novo = Hoje(atualizado=datetime.now(leitores.FUSO))
            evi = self.evi
            if self.cfg.ferramentas_hoje:
                hoje = self.data_hoje().isoformat()
                consultas = (
                    ("agenda", "list_calendar_events", {"days_ahead": 1, "limit": 25, "on_date": hoje}),
                    ("tarefas", "list_tasks", {"max_results": 25, "show_completed": False}),
                    ("lembretes", "list_reminders", {}),
                )
                for campo, nome, params in consultas:
                    self.chamadas[nome] += 1
                    status, texto = evi.ferramenta(nome, params)
                    if status == 200:
                        setattr(novo, campo, sem_links(texto))
                        if campo == "agenda":
                            novo.agenda_n = contar_eventos(texto)
                    else:
                        novo.erros[campo] = motivo(status)
            else:
                for campo in ("agenda", "tarefas", "lembretes"):
                    novo.erros[campo] = "consulta desligada (PAINEL_HOJE_FERRAMENTAS=0)"
            self.chamadas["whatsapp_pending"] += 1
            pend = evi.pendentes()
            if pend is None:
                novo.erros["pendentes"] = "não consegui ler as pendências"
            novo.pendentes = pend
            self.hoje = novo
        finally:
            self._lock_hoje.release()

    # ------------------------------------------------------------ leitura

    def resumo(self) -> Resumo:
        with self._lock:
            saude, metricas = self.saude, self.metricas
            docker_ok, containers = self.docker_ok, self.containers
            consultada = self._saude_pronta
        hoje = self.hoje
        try:
            mj = leitores.modo_jogo(self.cfg)
        except leitores.ArquivoProibido:
            mj = None
        try:
            n_missoes = leitores.missoes_precisam(self.cfg)
        except leitores.ArquivoProibido:
            n_missoes = 0
        ctl = self.controle
        return Resumo(
            saude=saude, saude_consultada=consultada, metricas=metricas,
            docker_ok=docker_ok, containers=containers, modo_jogo=mj,
            whatsapp_n=len(hoje.pendentes) if hoje.pendentes is not None else None,
            agenda_n=hoje.agenda_n, missoes_n=n_missoes,
            em_andamento=ctl.em_andamento if ctl else None,
            ultima=ctl.ultima if ctl else None, evi_erro=self.evi_erro,
        )
