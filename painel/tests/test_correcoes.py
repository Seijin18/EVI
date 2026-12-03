"""Volta de correção 1 (revisor-codigo): um teste por problema, que falhava antes da correção."""

import itertools
import json
import logging
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import PS_RODANDO, RAIZ
from painel import monitor as monitor_mod
from painel import processo
from painel.bandeja import Bandeja
from painel.config import Config
from painel.controle import Controle
from painel.monitor import Monitor
from painel.web import Painel, criar_app


# 1. a atualização (I/O lenta) não pode segurar resumo() e, com ele, GET /
def test_get_raiz_nao_espera_atualizacao_lenta(amb):
    (amb.docker_dir / "config.json").write_text(json.dumps({
        "info": {"codigo": 0, "dormir": 4}, "ps": {"saida": PS_RODANDO, "dormir": 4},
    }), encoding="utf-8")
    m = Monitor(amb.cfg)
    ctl = Controle(amb.cfg, m)
    cliente = TestClient(criar_app(Painel(amb.cfg, m, ctl, "t")), base_url="http://127.0.0.1:8090")
    fundo = threading.Thread(target=m.atualizar_rapido, daemon=True)
    fundo.start()  # sem atualizar o cache antes de medir
    time.sleep(0.5)
    t0 = time.monotonic()
    r = cliente.get("/")
    dt = time.monotonic() - t0
    em_curso = fundo.is_alive()
    fundo.join(15)
    assert r.status_code == 200
    assert em_curso, "a atualização deveria estar em curso durante o GET /"
    assert dt < 5, f"GET / levou {dt:.1f} s esperando a atualização"
    assert m.resumo().docker_ok is True  # e o cache foi atualizado no fim


# 3. ação do modo jogo com limite: falha "tempo esgotado", libera o bloqueio e não mata o filho
def test_modo_jogo_tempo_esgotado(amb, caplog):
    (amb.script_dir / "dormir.txt").write_text("4000", encoding="utf-8")
    cfg = Config.do_ambiente({**amb.env, "PAINEL_MODO_JOGO_TIMEOUT": "1"})
    procs = []

    def iniciar(cmd, **kw):
        p = processo.iniciar(cmd, **kw)
        procs.append(p)
        return p

    m = Monitor(cfg)
    ctl = Controle(cfg, m, iniciar=iniciar)
    with caplog.at_level(logging.INFO, logger="painel"):
        ctl.executar(ctl.pedir("jogo"))
        ctl.esperar(10)
    try:
        assert ctl.ultima["resultado"] == "falha: tempo esgotado"
        assert not ctl.ocupado
        assert procs[0].poll() is None, "o script não deve ser morto"
        assert f"pid {procs[0].pid}" in caplog.text
    finally:
        procs[0].wait(15)


# 4. texto de terceiros com quebra de linha continua marcado como «externo»
def test_externo_com_quebra_de_linha(pilha, amb):
    amb.evi_falsa.ferramentas["list_calendar_events"] = (
        "Próximos eventos (1):\n• 2026-12-03T10:00 — «externo:agenda»\nLinha um <b>x</b>\n"
        "Linha dois\n«/externo»\n  https://www.google.com/calendar/event?eid=abc")
    pilha.monitor.atualizar_rapido()
    pilha.monitor.atualizar_hoje()
    html = pilha.cliente.get("/bloco/hoje").text
    assert '<span class="externo" title="conteúdo de terceiros (agenda)">Linha um &lt;b&gt;x&lt;/b&gt;</span>' in html
    assert '<span class="externo" title="conteúdo de terceiros (agenda)">Linha dois</span>' in html
    assert "«externo" not in html and "«/externo»" not in html and "<b>x" not in html
    assert "https://www.google.com" not in html


# 5. Bandeja.atualizar() serializada entre threads
def test_atualizar_icone_serializado(pilha, monkeypatch):
    contador = itertools.count()
    monkeypatch.setattr(monitor_mod.Resumo, "dica", lambda self: f"dica {next(contador)}")

    class IconeFalso:
        def __init__(self):
            self.ativos = 0
            self.max_ativos = 0
            self.icon = None
            self.title = ""
            self._lk = threading.Lock()

        def update_menu(self):
            with self._lk:
                self.ativos += 1
                self.max_ativos = max(self.max_ativos, self.ativos)
            time.sleep(0.05)
            with self._lk:
                self.ativos -= 1

    b = Bandeja(pilha.monitor, pilha.controle, abrir=lambda: None, sair=lambda: None,
                confirmar=lambda t: False, avisar=lambda t: None)
    b.icon = IconeFalso()
    ts = [threading.Thread(target=b.atualizar) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert b.icon.max_ativos == 1


# 6. o botão "atualizar" do Hoje volta a funcionar quando a resposta é erro (JS real, no Edge)
EDGE = next((p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                         r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if Path(p).exists()),
            None)

PAGINA = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="painel-token" content="t"><title>inicio</title>
<script src="/static/painel.js" defer></script><script src="/teste.js" defer></script></head>
<body><section id="bloco-hoje" data-url="/bloco/hoje" data-intervalo="300">
<button type="button" data-atualizar="1" id="b">atualizar</button></section></body></html>"""

TESTE_JS = """document.getElementById("b").click();
setTimeout(function () {
  fetch("/resultado?disabled=" + document.getElementById("b").disabled);
}, 3000);"""


def _matar_edge_do_perfil(perfil: Path) -> None:
    """O msedge.exe repassa a outros processos: encerra todos os que usam o perfil do teste."""
    alvo = str(perfil).replace("'", "''")
    subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | Where-Object { "
                    f"$_.CommandLine -and $_.CommandLine.Contains('{alvo}') }} | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
                   capture_output=True, timeout=60)


@pytest.mark.skipif(EDGE is None, reason="Microsoft Edge não encontrado")
@pytest.mark.parametrize("modo", ["http500", "rede"])
def test_botao_atualizar_reabilita_no_erro(tmp_path, modo):
    js = (RAIZ / "painel" / "static" / "painel.js").read_bytes()
    resultado = threading.Event()
    valores: list[str] = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            caminho = self.path.split("?")[0]
            if caminho == "/resultado":
                valores.append(self.path.split("disabled=")[-1])
                resultado.set()
                corpo, tipo, codigo = b"", "text/plain", 204
                self.send_response(codigo)
                self.end_headers()
                return
            if caminho == "/bloco/hoje":
                if modo == "rede":
                    self.connection.close()  # falha de rede: sem resposta
                    return
                corpo, tipo, codigo = b"erro", "text/plain", 500
            elif caminho == "/static/painel.js":
                corpo, tipo, codigo = js, "application/javascript", 200
            elif caminho == "/teste.js":
                corpo, tipo, codigo = TESTE_JS.encode(), "application/javascript", 200
            else:
                corpo, tipo, codigo = PAGINA.encode(), "text/html; charset=utf-8", 200
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    perfil = tmp_path / "perfil-edge"
    edge = subprocess.Popen(
        [EDGE, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
         "--disable-extensions", "--disable-sync", "--disable-background-networking",
         f"--user-data-dir={perfil}", f"http://127.0.0.1:{srv.server_address[1]}/"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert resultado.wait(60), "a página de teste não respondeu"
    finally:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(edge.pid)], capture_output=True)
        _matar_edge_do_perfil(perfil)
        srv.shutdown()
        srv.server_close()
        time.sleep(1)
        shutil.rmtree(perfil, ignore_errors=True)
    assert valores == ["false"], valores
