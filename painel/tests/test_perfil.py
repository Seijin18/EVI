"""~Nome: a rota só do painel traz o nome do perfil e o número mascarado (evi-painel-whatsapp-perfil)."""

from conftest import CHAVE
from painel.evi import Evi, ler_env

CHAVE_PAINEL = "chave-painel-falsa-NAO-USAR-1a2b3c"


def test_le_a_chave_do_painel_do_env(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"EVI_API_KEY={CHAVE}\nEVI_PAINEL_KEY={CHAVE_PAINEL}\nOUTRA=x\n", encoding="utf-8")
    assert ler_env(env) == {"EVI_API_KEY": CHAVE, "EVI_PAINEL_KEY": CHAVE_PAINEL}


def test_usa_a_rota_do_painel_com_as_duas_chaves(evi_falsa):
    evi_falsa.chave_painel = CHAVE_PAINEL
    itens = Evi(evi_falsa.url, CHAVE, chave_painel=CHAVE_PAINEL).pendentes()
    assert evi_falsa.chamadas["/painel/whatsapp/pending"] == 1 and evi_falsa.chamadas["/whatsapp/pending"] == 0
    assert evi_falsa.chaves_painel == [CHAVE_PAINEL] and CHAVE in evi_falsa.chaves
    assert [(i["contato"], i["perfil"], i["numero"]) for i in itens] == [
        ("Fulano Contato", None, None),
        (None, "Bru <b>flor</b>", "+55 11 •••• 4127"),
        (None, None, "•••• 0101"),
        (None, None, None),  # número fora do formato mascarado é descartado
    ]


def test_sem_a_rota_ou_com_chave_errada_cai_na_rota_de_fatos(evi_falsa):
    itens = Evi(evi_falsa.url, CHAVE, chave_painel=CHAVE_PAINEL).pendentes()  # rota ainda não existe
    assert evi_falsa.chamadas["/whatsapp/pending"] == 1 and len(itens) == 2
    assert all(i["perfil"] is None for i in itens)
    evi_falsa.chave_painel = "outra-chave-qualquer-0000"
    assert len(Evi(evi_falsa.url, CHAVE, chave_painel=CHAVE_PAINEL).pendentes()) == 2


def test_sem_chave_do_painel_nem_tenta_a_rota(evi_falsa):
    evi_falsa.chave_painel = CHAVE_PAINEL
    Evi(evi_falsa.url, CHAVE).pendentes()
    assert evi_falsa.chamadas["/painel/whatsapp/pending"] == 0


def test_bloco_hoje_mostra_til_marcado_e_escapado(amb, evi_falsa):
    from painel.config import Config
    from painel.controle import Controle
    from painel.monitor import Monitor
    from painel.web import Painel

    evi_falsa.chave_painel = CHAVE_PAINEL
    env = amb.evi / ".env"
    env.write_text(env.read_text(encoding="utf-8") + f"EVI_PAINEL_KEY={CHAVE_PAINEL}\n", encoding="utf-8")
    cfg = Config.do_ambiente(amb.env)
    m = Monitor(cfg)
    m.atualizar_hoje()
    html = Painel(cfg, m, Controle(cfg, m), "t").bloco("hoje")
    assert '<span class="externo" title="nome do perfil, escrito pela própria pessoa">~Bru &lt;b&gt;flor&lt;/b&gt;</span>' in html
    assert "+55 11 •••• 4127" in html and "•••• 0101" in html
    assert html.count("sem nome salvo") == 1  # só a linha sem perfil e sem número
    assert "Fulano Contato" in html
