import pytest

from conftest import CHAVE
from falsos.evi_falsa import EviFalsa
from painel.evi import Evi, EviErro, ler_env, resumir_metricas


def test_le_so_as_duas_variaveis(amb):
    env = ler_env(amb.evi / ".env")
    assert set(env) == {"EVI_API_URL", "EVI_API_KEY"}


@pytest.mark.parametrize("nome", [
    "list_recent_whatsapp_messages", "summarize_whatsapp_messages", "search_whatsapp_conversation",
    "get_whatsapp_contact_info", "list_pending_commitments", "create_task", "schedule_event",
])
def test_recusa_ferramenta_fora_da_lista(evi_falsa, nome):
    evi = Evi(evi_falsa.url, CHAVE)
    with pytest.raises(EviErro):
        evi.ferramenta(nome, {})
    assert evi_falsa.chamadas["/run-task"] == 0


def test_ferramentas_da_lista(evi_falsa):
    evi = Evi(evi_falsa.url, CHAVE)
    for nome in ("list_calendar_events", "list_tasks", "list_reminders"):
        status, texto = evi.ferramenta(nome, {})
        assert status == 200 and texto


@pytest.mark.parametrize("url", ["http://exemplo.com:8002", "http://192.168.0.10:8002",
                                 "http://127.0.0.1.exemplo.com", "file:///c:/x", "ftp://127.0.0.1"])
def test_recusa_host_fora_do_loopback(url):
    with pytest.raises(EviErro):
        Evi(url, CHAVE)


def test_recusa_redirecionamento(evi_falsa):
    destino = EviFalsa()
    try:
        evi_falsa.redirecionar = destino.url
        evi = Evi(evi_falsa.url, CHAVE)
        assert evi.health() is None
        assert evi.pendentes() is None
        assert evi.ferramenta("list_tasks", {}) == (302, "")
        assert sum(destino.chamadas.values()) == 0
        assert CHAVE not in destino.chaves
    finally:
        destino.fechar()


def test_health_nao_manda_chave(evi_falsa):
    evi = Evi(evi_falsa.url, CHAVE)
    assert evi.health()["status"] == "ok"
    assert evi_falsa.chaves == []


def test_chave_nao_aparece_no_repr(evi_falsa):
    evi = Evi(evi_falsa.url, CHAVE)
    assert CHAVE not in repr(evi) and CHAVE not in str(evi)


def test_porta_fechada():
    evi = Evi("http://127.0.0.1:9", CHAVE)
    assert evi.health() is None
    assert evi.ferramenta("list_tasks", {})[0] == 0


def test_metricas():
    from falsos.evi_falsa import METRICAS
    m = resumir_metricas(METRICAS)
    assert m == {"requisicoes": 15, "turnos": 7, "latencia_ms": 100}


def test_pendentes_so_fatos(evi_falsa):
    evi_falsa.pendentes["items"].append({"ref": "invalida", "contato": "X", "ha_horas": 1})
    itens = Evi(evi_falsa.url, CHAVE).pendentes()
    assert [i["ref"] for i in itens] == ["c0123456789", "cabcdefabcd"]
