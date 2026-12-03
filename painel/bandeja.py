"""Ícone na área de notificação: cor do estado, dica curta e menu de controle.

A dica e o menu só têm estados, contagens e horas: nada de nomes nem títulos.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from dataclasses import dataclass
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

from .controle import ROTULOS_MJ, Controle, Recusa
from .monitor import Monitor, Resumo

log = logging.getLogger("painel")

NOME = "Painel EVI"
CORES = {
    "verde": ((46, 160, 67), "E"),
    "amarelo": ((212, 160, 23), "!"),
    "vermelho": ((215, 58, 73), "E"),
    "jogo": ((123, 75, 214), "J"),
    "andamento": ((31, 111, 235), "…"),
}

MB_YESNO, MB_OK = 0x4, 0x0
MB_ICONQUESTION, MB_ICONINFORMATION, MB_ICONWARNING = 0x20, 0x40, 0x30
MB_DEFBUTTON2, MB_SETFOREGROUND, MB_TOPMOST = 0x100, 0x10000, 0x40000
IDYES = 6


def caixa_sim_nao(texto: str, titulo: str = NOME) -> bool:
    """Confirmação nativa do Windows (Sim/Não, com "Não" como padrão)."""
    flags = MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST
    return ctypes.windll.user32.MessageBoxW(None, texto, titulo, flags) == IDYES


def caixa_aviso(texto: str, titulo: str = NOME) -> None:
    ctypes.windll.user32.MessageBoxW(None, texto, titulo,
                                     MB_OK | MB_ICONWARNING | MB_SETFOREGROUND | MB_TOPMOST)


def desenhar(tipo: str, tamanho: int = 64) -> Image.Image:
    rgb, letra = CORES.get(tipo, CORES["vermelho"])
    img = Image.new("RGBA", (tamanho, tamanho), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, tamanho - 3, tamanho - 3), fill=rgb + (255,), outline=(255, 255, 255, 255), width=3)
    try:
        fonte = ImageFont.truetype("segoeuib.ttf", int(tamanho * 0.55))
    except OSError:
        fonte = ImageFont.load_default()
    d.text((tamanho / 2, tamanho / 2), letra, fill=(255, 255, 255, 255), font=fonte, anchor="mm")
    return img


@dataclass
class Item:
    texto: str
    ativo: bool
    acao: str | None = None  # None = linha de estado (não clicável)
    padrao: bool = False


def itens_menu(r: Resumo, hab: dict[str, bool]) -> list[Item | None]:
    """Modelo do menu (testável sem o pystray). None = separador."""
    itens: list[Item | None] = [Item(t, False) for t in r.linhas_menu()]
    itens += [
        None,
        Item("Abrir painel", True, "abrir", padrao=True),
        Item(r.rotulo, hab["evi"], "evi"),
        Item(ROTULOS_MJ["jogo"], hab["jogo"], "jogo"),
        Item(ROTULOS_MJ["jogo_total"], hab["jogo_total"], "jogo_total"),
        Item(ROTULOS_MJ["volta"], hab["volta"], "volta"),
        None,
        Item("Atualizar", True, "atualizar"),
        Item("Sair", True, "sair"),
    ]
    return itens


class Bandeja:
    def __init__(self, monitor: Monitor, controle: Controle, abrir: Callable[[], None],
                 sair: Callable[[], None], confirmar: Callable[[str], bool] = caixa_sim_nao,
                 avisar: Callable[[str], None] = caixa_aviso):
        self.monitor = monitor
        self.controle = controle
        self._abrir = abrir
        self._sair = sair
        self.confirmar = confirmar
        self.avisar = avisar
        self.icon = None
        self._assinatura = None
        self._dialogo = threading.Lock()
        self._lock_icone = threading.Lock()
        controle.ao_mudar.append(self.atualizar)

    # ------------------------------------------------------------ ações

    def acionar(self, acao: str) -> str:
        """Pedir → confirmação Sim/Não → executar. Devolve o que aconteceu (para testes)."""
        if not self._dialogo.acquire(blocking=False):
            return "outra confirmação aberta"
        try:
            try:
                pedido = self.controle.pedir(acao)
            except Recusa as exc:
                self.avisar(exc.msg)
                return exc.msg
            if not self.confirmar(pedido.pergunta()):
                log.info("ação %s cancelada no ícone", pedido.rotulo)
                return "cancelado"
            try:
                self.controle.executar(pedido)
            except Recusa as exc:
                self.avisar(exc.msg)
                return exc.msg
            return "iniciado"
        finally:
            self._dialogo.release()
            self.atualizar()

    def clicar(self, acao: str) -> None:
        if acao == "abrir":
            self._abrir()
        elif acao == "atualizar":
            threading.Thread(target=self._forcar_atualizacao, daemon=True).start()
        elif acao == "sair":
            threading.Thread(target=self.pedir_saida, daemon=True).start()
        else:
            threading.Thread(target=self.acionar, args=(acao,), daemon=True).start()

    def _forcar_atualizacao(self) -> bool:
        feito = self.monitor.forcar_atualizacao()  # no máximo 1 vez a cada 5 s
        self.atualizar()
        return feito

    def pedir_saida(self) -> bool:
        andamento = self.controle.em_andamento
        if andamento:
            texto = (f"Há uma ação em andamento: {andamento['rotulo']}.\n\n"
                     "Sair do painel mesmo assim? A ação continua rodando até o fim; "
                     "só o painel fecha.")
            if not self.confirmar(texto):
                return False
        self._sair()
        return True

    # ------------------------------------------------------------ pystray

    def _menu(self):
        import pystray

        r = self.monitor.resumo()
        hab = self.controle.habilitadas(r.modo_jogo is not None)
        out = []
        for it in itens_menu(r, hab):
            if it is None:
                out.append(pystray.Menu.SEPARATOR)
            elif it.acao is None:
                out.append(pystray.MenuItem(it.texto, None, enabled=False))
            else:
                out.append(pystray.MenuItem(it.texto, (lambda a: lambda icon, item: self.clicar(a))(it.acao),
                                            enabled=it.ativo, default=it.padrao))
        return out

    def atualizar(self) -> None:
        # Chamado por várias threads (laço, fim de ação, menu): serializado, porque o pystray
        # destrói e recria menu e ícone a cada atualização.
        with self._lock_icone:
            if self.icon is None:
                return
            r = self.monitor.resumo()
            hab = self.controle.habilitadas(r.modo_jogo is not None)
            dica = r.dica()
            assinatura = (r.icone, dica, tuple(r.linhas_menu()), r.rotulo, tuple(sorted(hab.items())))
            if assinatura == self._assinatura:
                return
            try:
                if self._assinatura is None or assinatura[0] != self._assinatura[0]:
                    self.icon.icon = desenhar(r.icone)
                self.icon.title = dica
                self.icon.update_menu()
                self._assinatura = assinatura
            except Exception:  # noqa: BLE001
                log.exception("falha ao atualizar o ícone")

    def criar(self):
        import pystray

        r = self.monitor.resumo()
        self.icon = pystray.Icon("painel-evi", desenhar(r.icone), r.dica(),
                                 menu=pystray.Menu(self._menu))
        return self.icon

    def rodar(self) -> None:
        self.icon.run(setup=self._setup)

    def _setup(self, icon) -> None:
        icon.visible = True
        self.atualizar()

    def parar(self) -> None:
        if self.icon is not None:
            try:
                self.icon.visible = False
                self.icon.stop()
            except Exception:  # noqa: BLE001
                log.exception("falha ao parar o ícone")
