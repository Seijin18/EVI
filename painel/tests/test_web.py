"""Servidor: blocos, falhas, escape, Host/Origin/token e as duas etapas dos POST de controle."""

import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import CHAVE, RAIZ
from painel.config import Config
from painel.controle import Controle
from painel.monitor import Monitor
from painel.web import Painel, criar_app

TITULOS = ["EVI", "Hoje", "Dia do orquestrador", "Missões", "Notificações", "PC", "Melhorias"]


def _carregar(pilha):
    pilha.monitor.atualizar_rapido()
    pilha.monitor.atualizar_hoje()


def test_sete_blocos_com_dados(pilha):
    _carregar(pilha)
    r = pilha.cliente.get("/")
    assert r.status_code == 200
    html = r.text
    assert html.count('class="bloco"') == 7
    for t in TITULOS:
        assert f"<h2>{t}" in html
    # EVI
    assert "graph" in html and "evi-agent-api-1" in html and "Requisições: 15" in html
    assert "Turnos: 7" in html and "Latência média: 100 ms" in html
    assert html.count("/run-task") >= 10 and "Reiniciar a EVI" in html
    # Hoje
    assert "Dentista" in html and "Pagar conta" in html and "Nenhum lembrete pendente." in html
    assert "Fulano Contato" in html and "sem nome salvo" in html and "c0123456789" in html and "1 d 6 h" in html
    assert "https://www.google.com" not in html  # linha de link do evento não entra
    # Dia, missões, notificações, PC, melhorias
    assert "Corrigir o build" in html and "aprovar o merge" in html
    assert "/missao/2026-12-01-alfa" in html and "responder rodada 2" in html
    assert "orquestrador" in html and "03/12 09:00" in html
    assert "Modo jogo (pausar a EVI)" in html and "Última verificação do monitor: 03/12 00:00" in html
    assert "nenhum evento" in html
    assert "Preparo único do PowerShell" in html and "observando" in html


def test_dia_sem_registro(pilha, amb):
    for f in (amb.orq / "dias").iterdir():
        f.unlink()
    assert "sem registro hoje" in pilha.cliente.get("/bloco/dia").text


def test_pagina_da_missao_so_leitura(pilha):
    r = pilha.cliente.get("/missao/2026-12-01-alfa")
    assert r.status_code == 200
    assert "# Spec alfa" in r.text and "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text
    assert "<script>alert" not in r.text
    assert pilha.cliente.get("/missao/..%2F..%2Fevi").status_code == 404
    assert pilha.cliente.get("/missao/nao-existe").status_code == 404


def test_script_em_titulo_de_evento_sai_escapado(pilha, amb):
    amb.evi_falsa.ferramentas["list_calendar_events"] = (
        "Próximos eventos (1):\n• 2026-12-03T10:00 — «externo:agenda»<script>alert('x')</script><img src=x onerror=alert(1)>«/externo»")
    _carregar(pilha)
    html = pilha.cliente.get("/bloco/hoje").text
    assert "<script>alert" not in html and "<img src=x" not in html
    assert "&lt;script&gt;" in html
    assert 'class="externo"' in html  # marcado como conteúdo de terceiros


def test_chave_nao_aparece(pilha, amb, caplog):
    import logging
    with caplog.at_level(logging.DEBUG):
        _carregar(pilha)
        textos = [pilha.cliente.get("/").text, pilha.cliente.get("/missao/2026-12-01-alfa").text]
        textos += [pilha.cliente.get(f"/bloco/{b}").text for b in
                   ("evi", "hoje", "dia", "missoes", "notificacoes", "pc", "melhorias")]
        r = pilha.cliente.post("/acao/jogo/preparar", headers=pilha.cabecalhos)
        textos.append(r.text)
        nonce = re.search(r'data-confirmar="([^"]+)"', r.text).group(1)
        textos.append(pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos,
                                         json={"nonce": nonce}).text)
        pilha.controle.esperar(30)
    resumo = pilha.monitor.resumo()
    textos += [resumo.dica(), *resumo.linhas_menu(), caplog.text]
    for f in amb.logs.glob("*"):
        textos.append(f.read_text(encoding="utf-8", errors="replace"))
    for t in textos:
        assert CHAVE not in t
    assert amb.evi_falsa.chaves and set(amb.evi_falsa.chaves) == {CHAVE}  # a chave só vai à EVI


def test_evi_porta_fechada(amb):
    (amb.evi / ".env").write_text(f"EVI_API_URL=http://127.0.0.1:9\nEVI_API_KEY={CHAVE}\n", encoding="utf-8")
    amb.docker(ps="evi-agent-api-1\texited\tExited (1)\tagent-api\n")
    m = Monitor(amb.cfg)
    ctl = Controle(amb.cfg, m)
    cliente = TestClient(criar_app(Painel(amb.cfg, m, ctl, "t")), base_url="http://127.0.0.1:8090")
    m.atualizar_rapido()
    m.atualizar_hoje()
    t0 = time.monotonic()
    r = cliente.get("/")
    assert time.monotonic() - t0 < 5 and r.status_code == 200
    evi = cliente.get("/bloco/evi").text
    hoje = cliente.get("/bloco/hoje").text
    assert "EVI não respondeu" in evi and "EVI não respondeu" in hoje
    assert ">Iniciar a EVI</button>" in evi
    for t in TITULOS:
        assert f"<h2>{t}" in r.text
    assert "Corrigir o build" in r.text and "Preparo único" in r.text


def test_evi_pausada_modo_jogo(pilha, amb):
    amb.modo_jogo(True)
    amb.evi_falsa.responde = False
    _carregar(pilha)
    evi = pilha.cliente.get("/bloco/evi").text
    hoje = pilha.cliente.get("/bloco/hoje").text
    assert "EVI pausada (modo jogo desde 14:32)" in evi and "EVI pausada (modo jogo desde 14:32)" in hoje
    assert "Iniciar a EVI (sai do modo jogo)" in evi


def test_docker_parado(pilha, amb):
    amb.docker(info=1)
    amb.evi_falsa.responde = False
    _carregar(pilha)
    evi = pilha.cliente.get("/bloco/evi").text
    assert "Docker parado" in evi and "Iniciar a EVI (abre o Docker)" in evi


def test_degradada_no_bloco(pilha, amb):
    amb.evi_falsa.status = "degraded"
    amb.evi_falsa.checks["whatsapp"]["ok"] = False
    amb.evi_falsa.checks["windmill"]["ok"] = False
    _carregar(pilha)
    evi = pilha.cliente.get("/bloco/evi").text
    assert "⚠ degradada: whatsapp, windmill" in evi and "Reiniciar a EVI" in evi


def test_notificacao_nova_aparece(pilha, amb):
    antes = pilha.cliente.get("/bloco/notificacoes").text
    assert "origem-nova" not in antes
    with (amb.evi / "logs" / "notify.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "2026-12-03T18:00:00+00:00", "source": "origem-nova", "chars": 5,
                             "delivered": False, "reason": "x", "status": 502}) + "\n")
    assert "origem-nova" in pilha.cliente.get("/bloco/notificacoes").text


def test_intervalos_de_atualizacao(pilha):
    html = pilha.cliente.get("/").text
    ints = dict(re.findall(r'data-url="/bloco/(\w+)" data-intervalo="(\d+)"', html))
    assert set(ints) == {"evi", "hoje", "dia", "missoes", "notificacoes", "pc", "melhorias"}
    assert int(ints["hoje"]) <= 300
    assert all(int(v) <= 30 for k, v in ints.items() if k != "hoje")
    assert 'data-atualizar="1"' in pilha.cliente.get("/bloco/hoje").text


def test_atualizar_hoje(pilha, amb):
    _carregar(pilha)
    antes = amb.evi_falsa.chamadas["task:list_tasks"]
    amb.evi_falsa.ferramentas["list_tasks"] = "Tarefas abertas (1):\n• «externo:tarefa»Nova tarefa«/externo» — sem prazo"
    time.sleep(0.01)
    pilha.monitor._forcado_ts = None
    assert "Nova tarefa" in pilha.cliente.get("/bloco/hoje?atualizar=1",
                                              headers={"X-Painel-Token": "token-de-teste"}).text
    assert amb.evi_falsa.chamadas["task:list_tasks"] == antes + 1


# ---------------------------------------------------------------- HTTP


def test_host_errado(pilha):
    assert pilha.cliente.get("/", headers={"Host": "exemplo.com"}).status_code in (400, 421)
    assert pilha.cliente.get("/", headers={"Host": "127.0.0.1:8090"}).status_code == 200
    assert pilha.cliente.get("/", headers={"Host": "localhost:8090"}).status_code == 200
    assert pilha.cliente.get("/", headers={"Host": "127.0.0.1:9999"}).status_code == 400


def test_post_raiz_405(pilha):
    assert pilha.cliente.post("/").status_code == 405
    assert pilha.cliente.post("/bloco/evi").status_code == 405


@pytest.mark.parametrize("cab", [
    {},
    {"Origin": "http://127.0.0.1:8090"},
    {"X-Painel-Token": "token-de-teste"},
    {"Origin": "http://evil.example", "X-Painel-Token": "token-de-teste"},
    {"Origin": "http://localhost:8090", "X-Painel-Token": "token-de-teste"},
    {"Origin": "http://127.0.0.1:8090", "X-Painel-Token": "errado"},
])
def test_post_controle_sem_token_ou_origin(pilha, amb, cab):
    for url in ("/acao/jogo/preparar", "/acao/evi/preparar", "/acao/confirmar"):
        assert pilha.cliente.post(url, headers=cab, json={"nonce": "x"}).status_code == 403
    assert amb.args_script() == []


def test_post_sem_confirmacao_nao_roda(pilha, amb):
    r = pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos, json={"nonce": "inventado"})
    assert r.status_code == 400
    r = pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos, json={})
    assert r.status_code == 400
    # preparar sozinho também não roda nada
    assert pilha.cliente.post("/acao/jogo/preparar", headers=pilha.cabecalhos).status_code == 200
    time.sleep(0.5)
    assert amb.args_script() == [] and not pilha.controle.ocupado


def test_fluxo_de_confirmacao_na_pagina(pilha, amb):
    _carregar(pilha)
    r = pilha.cliente.post("/acao/evi/preparar", headers=pilha.cabecalhos)
    assert r.status_code == 200 and 'class="confirmacao"' in r.text
    assert "Reiniciar a EVI" in r.text and "compose restart" in r.text
    nonce = re.search(r'data-confirmar="([^"]+)"', r.text).group(1)
    r2 = pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos, json={"nonce": nonce})
    assert r2.status_code == 200 and "em andamento" in r2.text
    # o nonce é de uso único
    assert pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos,
                              json={"nonce": nonce}).status_code == 400
    pilha.controle.esperar(30)
    assert pilha.controle.ultima["resultado"] == "ok"
    evi = pilha.cliente.get("/bloco/evi").text
    assert "Última ação: Reiniciar a EVI" in evi and "— ok" in evi


def test_409_com_acao_em_andamento(pilha, amb):
    (amb.script_dir / "dormir.txt").write_text("1500", encoding="utf-8")
    r = pilha.cliente.post("/acao/jogo/preparar", headers=pilha.cabecalhos)
    nonce_jogo = re.search(r'data-confirmar="([^"]+)"', r.text).group(1)
    r = pilha.cliente.post("/acao/jogo_total/preparar", headers=pilha.cabecalhos)
    nonce_total = re.search(r'data-confirmar="([^"]+)"', r.text).group(1)
    assert pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos,
                              json={"nonce": nonce_jogo}).status_code == 200
    assert pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos,
                              json={"nonce": nonce_total}).status_code == 409
    assert pilha.cliente.post("/acao/evi/preparar", headers=pilha.cabecalhos).status_code == 409
    pc = pilha.cliente.get("/bloco/pc").text
    assert "em andamento: Modo jogo (pausar a EVI)" in pc
    assert pc.count("disabled") == 3
    pilha.controle.esperar(30)
    assert amb.args_script() == ["jogo"]


def test_estado_mudou_na_pagina(pilha, amb):
    _carregar(pilha)
    r = pilha.cliente.post("/acao/evi/preparar", headers=pilha.cabecalhos)
    nonce = re.search(r'data-confirmar="([^"]+)"', r.text).group(1)
    amb.modo_jogo(True)
    r2 = pilha.cliente.post("/acao/confirmar", headers=pilha.cabecalhos, json={"nonce": nonce})
    assert r2.status_code == 409 and "o estado da EVI mudou, tente de novo" in r2.text
    assert not [c for c in amb.chamadas_docker() if c["args"][:1] == ["compose"]]


def test_acao_desconhecida(pilha):
    assert pilha.cliente.post("/acao/apagar/preparar", headers=pilha.cabecalhos).status_code == 400


# ---------------------------------------------------------------- nada de fora / termos proibidos


def _arquivos_projeto():
    for p in RAIZ.rglob("*"):
        if p.is_file() and not ({".venv", ".git", "__pycache__", ".pytest_cache", "logs"} & set(p.parts)):
            yield p


def test_nada_de_fora_nos_templates_e_estaticos():
    pasta = RAIZ / "painel"
    for p in list((pasta / "templates").glob("*")) + list((pasta / "static").glob("*")):
        texto = p.read_text(encoding="utf-8")
        for url in re.findall(r"https?://[^\s\"'<>)]+", texto):
            assert re.match(r"https?://(127\.0\.0\.1|localhost)([:/]|$)", url), (p.name, url)


TERMOS = ["evi-leitor", "EVI_WORKSPACE", "evolution_webhook", "telegram.jsonl", "whatsapp/deliver",
          "list_recent_whatsapp", "summarize_whatsapp", "search_whatsapp", "get_whatsapp_contact",
          "list_pending_commitments", "compose down", "compose up", "compose rm", "--profile", "volume rm"]


def test_termos_proibidos_so_onde_pode():
    for p in _arquivos_projeto():
        rel = p.relative_to(RAIZ).as_posix()
        if rel == "README.md" or rel.startswith("tests/"):
            continue
        try:
            linhas = p.read_text(encoding="utf-8-sig").splitlines()
        except UnicodeDecodeError:
            continue
        for ln in linhas:
            achados = [t for t in TERMOS if t in ln]
            if achados:
                # só a lista de proibidos dos leitores pode citar esses nomes
                assert rel == "painel/leitores.py" and ln.startswith("PROIBIDOS = "), (rel, achados, ln)
