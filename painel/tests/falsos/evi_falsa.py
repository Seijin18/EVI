"""EVI FALSA: servidor HTTP em 127.0.0.1 com /health, /metrics, /whatsapp/pending,
/painel/whatsapp/pending e /run-task.

Conta as chamadas por rota e guarda os cabeçalhos X-Api-Key recebidos.
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

METRICAS = """# HELP evi_http_requests_total Total HTTP requests
# TYPE evi_http_requests_total counter
evi_http_requests_total{method="GET",path="/health",status="200"} 10.0
evi_http_requests_total{method="POST",path="/chat",status="200"} 5.0
evi_turns_total{channel="telegram",outcome="ok"} 7.0
evi_http_request_duration_seconds_sum{method="GET",path="/health"} 1.5
evi_http_request_duration_seconds_count{method="GET",path="/health"} 15.0
"""


class EviFalsa:
    def __init__(self):
        self.status = "ok"
        self.checks = {"graph": {"ok": True, "detail": "initialized"},
                       "postgres": {"ok": True, "detail": "ok"},
                       "whatsapp": {"ok": True, "detail": "open"},
                       "windmill": {"ok": True, "detail": "ok"}}
        self.responde = True
        self.chamadas: Counter = Counter()
        self.chaves: list[str] = []
        self.ferramentas: dict[str, str] = {
            "list_calendar_events": "Próximos eventos (2):\n• 2026-12-03T10:00 — «externo:agenda»Reunião X«/externo»\n  https://www.google.com/calendar/event?eid=abc\n• 2026-12-03T15:00 — «externo:agenda»Dentista«/externo»",
            "list_tasks": "Tarefas abertas (1):\n• [abc12345] «externo:tarefa»Pagar conta«/externo» — sem prazo",
            "list_reminders": "Nenhum lembrete pendente.",
        }
        self.pendentes = {"items": [{"ref": "c0123456789", "contato": "Fulano Contato", "ha_horas": 5},
                                    {"ref": "cabcdefabcd", "contato": None, "ha_horas": 30}],
                          "total": 2, "sem_nome": 1}
        self.chave_painel: str | None = None  # None = a rota do painel não existe (404)
        self.pendentes_painel = {"items": [
            {"ref": "c0123456789", "contato": "Fulano Contato", "perfil": None, "numero": None, "ha_horas": 5},
            {"ref": "cabcdefabcd", "contato": None, "perfil": "Bru <b>flor</b>", "numero": "+55 11 •••• 4127", "ha_horas": 30},
            {"ref": "c1111111111", "contato": None, "perfil": None, "numero": "•••• 0101", "ha_horas": 2},
            {"ref": "c2222222222", "contato": None, "perfil": None, "numero": "11999990000", "ha_horas": 1}],
            "total": 4, "sem_nome": 3}
        self.chaves_painel: list[str] = []
        self.redirecionar: str | None = None
        falsa = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _enviar(self, codigo, corpo, tipo="application/json"):
                dados = corpo.encode("utf-8") if isinstance(corpo, str) else corpo
                self.send_response(codigo)
                self.send_header("Content-Type", tipo)
                self.send_header("Content-Length", str(len(dados)))
                self.end_headers()
                self.wfile.write(dados)

            def _tratar(self, metodo):
                rota = self.path.split("?")[0]
                falsa.chamadas[rota] += 1
                if self.headers.get("X-Api-Key"):
                    falsa.chaves.append(self.headers.get("X-Api-Key"))
                corpo = None
                if metodo == "POST":
                    n = int(self.headers.get("Content-Length") or 0)
                    corpo = json.loads(self.rfile.read(n) or b"{}")
                if falsa.redirecionar:
                    self.send_response(302)
                    self.send_header("Location", falsa.redirecionar + self.path)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if not falsa.responde:
                    self._enviar(503, "{}")
                    return
                if rota == "/health":
                    self._enviar(200, json.dumps({"status": falsa.status, "checks": falsa.checks}))
                elif rota == "/metrics":
                    self._enviar(200, METRICAS, "text/plain")
                elif rota == "/whatsapp/pending":
                    self._enviar(200, json.dumps(falsa.pendentes))
                elif rota == "/painel/whatsapp/pending":
                    recebida = self.headers.get("X-Painel-Key") or ""
                    falsa.chaves_painel.append(recebida)
                    if falsa.chave_painel is None:
                        self._enviar(404, "{}")
                    elif recebida != falsa.chave_painel:
                        self._enviar(401, "{}")
                    else:
                        self._enviar(200, json.dumps(falsa.pendentes_painel))
                elif rota == "/run-task":
                    tarefa = (corpo or {}).get("task", "")
                    falsa.chamadas["task:" + tarefa] += 1
                    if tarefa in falsa.ferramentas:
                        self._enviar(200, json.dumps({"result": falsa.ferramentas[tarefa]}))
                    else:
                        self._enviar(404, "{}")
                else:
                    self._enviar(404, "{}")

            def do_GET(self):
                self._tratar("GET")

            def do_POST(self):
                self._tratar("POST")

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.porta = self.servidor.server_address[1]
        self.url = f"http://127.0.0.1:{self.porta}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def fechar(self):
        self.servidor.shutdown()
        self.servidor.server_close()
