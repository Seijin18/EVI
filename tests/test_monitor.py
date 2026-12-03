import time

import pytest

from conftest import CHAVE, PS_PARADO
from painel.bandeja import itens_menu
from painel.config import Config
from painel.controle import Controle
from painel.monitor import MAX_DICA, Monitor, Resumo, contar_eventos, cor


def _resumo(**kw):
    base = dict(saude=None, saude_consultada=True, metricas=None, docker_ok=True, containers=[],
                modo_jogo=None, whatsapp_n=2, agenda_n=3, missoes_n=1)
    base.update(kw)
    return Resumo(**base)


def _saude(status, falhas=()):
    checks = {n: {"ok": n not in falhas, "detalhe": ""} for n in
              ("graph", "postgres", "qdrant", "windmill", "ollama", "contact_memory", "whatsapp")}
    return {"status": status, "checks": checks}


@pytest.mark.parametrize("status,esperado", [("ok", "verde"), ("degraded", "amarelo"),
                                             ("down", "vermelho"), (None, "vermelho")])
def test_cor(status, esperado):
    assert cor(_saude(status) if status else None) == esperado


def test_icone_jogo_e_andamento():
    assert _resumo(saude=_saude("ok")).icone == "verde"
    assert _resumo(saude=_saude("ok"), modo_jogo={"desde": None, "total": False}).icone == "jogo"
    r = _resumo(saude=_saude("ok"), modo_jogo={"desde": None, "total": False},
                em_andamento={"acao": "volta", "rotulo": "x", "hora": "10:00"})
    assert r.icone == "andamento"


def test_degradada_e_aviso_no_status():
    r = _resumo(saude=_saude("degraded", ("whatsapp", "windmill")))
    assert r.texto_evi() == "⚠ degradada: windmill, whatsapp"
    assert r.dica().startswith("EVI: ⚠ degradada: windmill, whatsapp")
    assert r.linhas_menu()[0] == "EVI: ⚠ degradada: windmill, whatsapp"
    # continua ligada: a ação oferecida é reiniciar
    r.containers = [type("C", (), {"servico": "agent-api", "estado": "running"})()]
    assert r.rotulo == "Reiniciar a EVI"


def test_dica_ate_127_sem_terceiros():
    todos = ("graph", "postgres", "qdrant", "windmill", "ollama", "contact_memory", "whatsapp")
    casos = [
        _resumo(saude=_saude("degraded", todos), whatsapp_n=123, missoes_n=45,
                em_andamento={"acao": "evi", "rotulo": "Reiniciar a EVI", "hora": "10:00"}),
        _resumo(saude=_saude("ok")),
        _resumo(saude=None, docker_ok=False),
        _resumo(modo_jogo={"desde": None, "total": True}),
    ]
    for r in casos:
        d = r.dica()
        assert len(d) <= MAX_DICA, d
        assert "WhatsApp:" in d and "Missões:" in d and "Modo jogo:" in d and d.startswith("EVI:")
    assert casos[2].dica().startswith("EVI: Docker parado")


def test_dica_e_menu_nao_tem_nomes(pilha, amb):
    pilha.monitor.atualizar_rapido()
    pilha.monitor.atualizar_hoje()
    r = pilha.monitor.resumo()
    assert r.whatsapp_n == 2 and r.agenda_n == 2
    textos = [r.dica(), *[i.texto for i in itens_menu(r, pilha.controle.habilitadas(False)) if i]]
    proibidos = ("Fulano", "Reunião", "Dentista", "Pagar", "alfa", "beta", "Corrigir", CHAVE)
    for t in textos:
        assert not any(p in t for p in proibidos), t


def test_menu_linhas_e_habilitados(pilha):
    pilha.monitor.atualizar_rapido()
    pilha.monitor.atualizar_hoje()
    r = pilha.monitor.resumo()
    itens = itens_menu(r, pilha.controle.habilitadas(False))
    estado = [i.texto for i in itens if i and i.acao is None]
    assert estado == ["EVI: ok", "Modo jogo: desligado", "WhatsApp: 2 esperando",
                      "Agenda: 2 eventos hoje", "Missões: 1 precisam de você"]
    acoes = {i.acao: (i.texto, i.ativo) for i in itens if i and i.acao}
    assert acoes["abrir"] == ("Abrir painel", True)
    assert acoes["evi"] == ("Reiniciar a EVI", True)
    assert acoes["jogo"][1] and acoes["jogo_total"][1] and not acoes["volta"][1]
    assert acoes["jogo"][0] == "Modo jogo (pausar a EVI)"
    assert acoes["jogo_total"][0] == "Modo jogo total (fecha Docker e WSL)"
    assert acoes["volta"][0] == "Voltar do modo jogo"
    assert {"atualizar", "sair"} <= set(acoes)


def test_menu_com_modo_jogo_e_andamento(pilha, amb):
    amb.modo_jogo(True)
    r = pilha.monitor.resumo()
    assert "Modo jogo: ligado desde 14:32" in r.linhas_menu()
    hab = pilha.controle.habilitadas(True)
    assert hab == {"evi": True, "jogo": False, "jogo_total": False, "volta": True}
    pilha.controle.em_andamento = {"acao": "volta", "rotulo": "Voltar do modo jogo", "hora": "10:00"}
    assert not any(pilha.controle.habilitadas(True).values())
    assert "Em andamento: Voltar do modo jogo (desde 10:00)" in pilha.monitor.resumo().linhas_menu()


def test_vermelho_com_porta_fechada(amb):
    env = dict(amb.env)
    (amb.evi / ".env").write_text(f"EVI_API_URL=http://127.0.0.1:9\nEVI_API_KEY={CHAVE}\n", encoding="utf-8")
    cfg = Config.do_ambiente(env)
    m = Monitor(cfg)
    t0 = time.monotonic()
    m.atualizar_rapido()
    assert time.monotonic() - t0 < 30
    r = m.resumo()
    assert r.cor == "vermelho" and r.icone == "vermelho"
    assert r.texto_evi() == "EVI não respondeu"


def test_contar_eventos():
    assert contar_eventos("Próximos eventos (4):\n• a") == 4
    assert contar_eventos("Nenhum evento em 2026-12-03.") == 0
    assert contar_eventos("algo estranho") is None


class Relogio:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_ritmo_de_chamadas(amb):
    """Em 10 min simulados, com o laço do ícone (1 s) e a janela (blocos) lendo o cache."""
    rel = Relogio()
    m = Monitor(amb.cfg, relogio=rel)
    ctl = Controle(amb.cfg, m)
    from painel.web import Painel
    painel = Painel(amb.cfg, m, ctl, token="t")
    for _ in range(600):  # 600 s
        m.atualizar_rapido()
        m.atualizar_hoje()
        m.resumo()
        painel.bloco("evi")
        painel.bloco("hoje")
        rel.t += 1
    # 600 s / 30 s = 20 janelas (+1 da primeira)
    assert m.chamadas["health"] <= 21
    assert m.chamadas["docker_info"] <= 21 and m.chamadas["docker_ps"] <= 21
    assert amb.evi_falsa.chamadas["/health"] == m.chamadas["health"]
    ps = [c for c in amb.chamadas_docker() if c["args"][0] == "ps"]
    info = [c for c in amb.chamadas_docker() if c["args"][0] == "info"]
    assert len(ps) <= 21 and len(info) <= 21
    # 600 s / 300 s = 2 janelas (+1 da primeira)
    for nome in ("list_calendar_events", "list_tasks", "list_reminders"):
        assert amb.evi_falsa.chamadas["task:" + nome] <= 3
    assert amb.evi_falsa.chamadas["/whatsapp/pending"] <= 3
    # "Atualizar" força, mas no máximo uma vez a cada 5 s
    antes = amb.evi_falsa.chamadas["task:list_tasks"]
    for _ in range(10):
        m.atualizar_hoje(forcar=True)
    assert amb.evi_falsa.chamadas["task:list_tasks"] == antes + 1

    # ... também pelo menu do ícone e pela página (?atualizar=1), que dividem o mesmo limite
    from fastapi.testclient import TestClient

    from painel.bandeja import Bandeja
    from painel.web import criar_app
    b = Bandeja(m, ctl, abrir=lambda: None, sair=lambda: None, confirmar=lambda t: False,
                avisar=lambda t: None)
    cliente = TestClient(criar_app(painel), base_url="http://127.0.0.1:8090")
    rel.t += 10
    h0, i0 = amb.evi_falsa.chamadas["/health"], m.chamadas["docker_info"]
    t0, p0 = amb.evi_falsa.chamadas["task:list_tasks"], amb.evi_falsa.chamadas["/whatsapp/pending"]
    for _ in range(10):
        b._forcar_atualizacao()
        assert cliente.get("/bloco/hoje?atualizar=1", headers={"X-Painel-Token": "t"}).status_code == 200
    assert amb.evi_falsa.chamadas["/health"] - h0 == 1
    assert m.chamadas["docker_info"] - i0 == 1
    assert amb.evi_falsa.chamadas["task:list_tasks"] - t0 == 1
    assert amb.evi_falsa.chamadas["/whatsapp/pending"] - p0 == 1
    # sem o token da página, ?atualizar=1 é recusado e não chama a EVI
    rel.t += 10
    for _ in range(5):
        assert cliente.get("/bloco/hoje?atualizar=1").status_code == 403
    assert amb.evi_falsa.chamadas["task:list_tasks"] - t0 == 1


def test_hoje_nao_chama_com_evi_fora(amb):
    amb.evi_falsa.responde = False
    m = Monitor(amb.cfg)
    m.atualizar_rapido()
    m.atualizar_hoje()
    assert amb.evi_falsa.chamadas["/run-task"] == 0


def test_estado_docker_parado(amb):
    amb.docker(info=1)
    m = Monitor(amb.cfg)
    m.atualizar_rapido()
    r = m.resumo()
    assert r.docker_ok is False and r.estado == "B" and r.rotulo == "Iniciar a EVI (abre o Docker)"


def test_estado_api_parada(amb):
    amb.docker(ps=PS_PARADO)
    m = Monitor(amb.cfg)
    m.atualizar_rapido()
    assert m.resumo().estado == "C"
