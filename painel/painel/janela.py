"""Janela própria (pywebview/WebView2) com a página do painel.

Fechar no X só esconde; "Abrir painel" mostra a mesma janela de novo; "Sair" destrói de vez.
"""

from __future__ import annotations

import logging
import threading

log = logging.getLogger("painel")

TITULO = "Painel EVI"


class Janela:
    def __init__(self, url: str, icone=None):
        import webview

        self._webview = webview
        self.url = url
        self.icone = str(icone) if icone else None  # .ico da barra de tarefas e da barra de título
        self.saindo = False
        self.visivel = False
        self.window = webview.create_window(TITULO, url, hidden=True, width=1320, height=880,
                                            min_size=(720, 480), text_select=True)
        self.window.events.closing += self._ao_fechar

    def _ao_fechar(self):
        if self.saindo:
            return True
        # Cancela o fechamento e só esconde (o ícone continua na bandeja).
        threading.Thread(target=self.esconder, daemon=True).start()
        return False

    def esconder(self) -> None:
        try:
            self.window.hide()
            self.visivel = False
        except Exception:  # noqa: BLE001
            log.exception("falha ao esconder a janela")

    def mostrar(self) -> None:
        try:
            self.window.show()
            self.window.restore()
            # traz para a frente
            self.window.on_top = True
            self.window.on_top = False
            self.visivel = True
        except Exception:  # noqa: BLE001
            log.exception("falha ao mostrar a janela")

    def destruir(self) -> None:
        self.saindo = True
        try:
            self.window.destroy()
        except Exception:  # noqa: BLE001
            log.exception("falha ao fechar a janela")

    def rodar(self, ao_iniciar=None) -> None:
        """Bloqueia a thread principal até a janela ser destruída."""
        self._webview.start(ao_iniciar, private_mode=True, icon=self.icone)
