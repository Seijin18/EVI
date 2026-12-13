"""Dados de pior caso (break-ui): o que quebrava no painel com dados reais mas pouco gentis."""

from types import SimpleNamespace as NS

from jinja2 import Environment, FileSystemLoader

from painel import marca
from painel.web import (AQUI, _horas, data_curta, duracao_ms, linhas_externo, lista_externo,
                        maiores, marcar_externo, milhar)


def _env():
    env = Environment(loader=FileSystemLoader(str(AQUI / "templates")), autoescape=True,
                      trim_blocks=True, lstrip_blocks=True)
    env.filters.update(externo=marcar_externo, linhas_externo=linhas_externo, horas=_horas,
                       lista_externo=lista_externo, maiores=maiores, milhar=milhar,
                       duracao_ms=duracao_ms, data_curta=data_curta)
    env.globals["marca"] = marca.svg
    return env


def _hoje(**h):
    base = dict(agenda="", tarefas="", lembretes="", pendentes=[], erros={})
    base.update(h)
    return _env().get_template("bloco_hoje.html").render(titulo="Hoje", h=NS(**base), atualizado=None)


def test_sem_bolinha_dupla_e_cabecalho_fora_da_lista():
    l = lista_externo("Próximos eventos (2):\n• 10:00 «externo:agenda»Aula«/externo»\n• 11:00 «externo:agenda»Banca«/externo»")
    assert str(l["cabecalho"]) == "Próximos eventos (2)"
    assert [str(i).startswith("10:00") for i in l["itens"]] == [True, False]
    assert not any("•" in str(i) for i in l["itens"])


def test_quebra_dentro_do_titulo_de_terceiros_continua_o_mesmo_item():
    itens = linhas_externo("• 10:00 — «externo:agenda»Linha um\nLinha dois«/externo»\n• 11:00 — «externo:agenda»Outro«/externo»")
    assert len(itens) == 2
    assert str(itens[0]).count('<span class="externo"') == 2 and "<br>" in str(itens[0])


def test_lista_limitada_com_resto():
    texto = "\n".join(f"• tarefa {i}" for i in range(20))
    l = lista_externo(texto, 8)
    assert len(l["itens"]) == 8 and l["resto"] == 12


def test_perfil_em_arabe_isolado_do_numero():
    html = _hoje(pendentes=[{"ref": "c0000000001", "contato": None, "perfil": "نور الهدى",
                             "numero": "+55 12 •••• 5772", "ha_horas": 3}])
    assert '<bdi><span class="externo" title="nome do perfil, escrito pela própria pessoa">~نور الهدى</span></bdi>' in html


def test_whatsapp_vem_antes_da_agenda_e_mostra_ate_10():
    pend = [{"ref": f"c{i:010x}", "contato": f"Pessoa {i}", "perfil": None, "numero": None, "ha_horas": 1284}
            for i in range(50)]
    html = _hoje(agenda="• evento", pendentes=pend)
    assert html.index("Esperando resposta no WhatsApp") < html.index("Agenda")
    assert html.count("<tr>") == 11  # cabeçalho + 10
    assert "+40 a mais" in html and "50 ou mais" in html
    assert '<td class="fixo">53 d 12 h</td>' in html


def test_filtro_com_mais_de_8_status_mostra_os_6_maiores():
    status = ["a"] * 5 + ["b"] * 4 + ["c", "d", "e", "f", "g", "h", "i"]
    props = [NS(num=i, titulo="t", status=s) for i, s in enumerate(status)]
    html = _env().get_template("bloco_melhorias.html").render(titulo="Melhorias", propostas=props)
    assert 'data-filtrar=""' in html
    assert html.count('class="chip" data-filtrar="') - html.count('data-filtrar="@aberto"') - 1 == 6
    assert 'data-filtrar="a"' in html and 'data-filtrar="b"' in html


def test_data_da_spec_nao_quebra():
    assert str(data_curta("aprovada em 2026-12-11")) == 'aprovada em <span class="fixo">11/12</span>'
    assert "&lt;b&gt;" in str(data_curta("<b>"))


def test_numeros_formatados():
    assert milhar(1284093) == "1.284.093" and milhar(None) == "—"
    assert duracao_ms(840) == "840 ms" and duracao_ms(12873) == "12,9 s"


def test_pagina_em_duas_colunas_sem_repetir_bloco(pilha):
    """Duas colunas independentes (sem buraco ao lado do bloco mais baixo), cada bloco uma vez."""
    import re

    from painel.web import BLOCOS, COLUNAS

    html = pilha.cliente.get("/").text
    assert html.count('<div class="coluna">') == 2
    assert sorted(n for col in COLUNAS for n in col) == sorted(BLOCOS)
    ordem = dict(re.findall(r'id="bloco-(\w+)"[^>]*data-ordem="(\d)"', html))
    assert ordem == {n: str(i + 1) for i, n in enumerate(BLOCOS)}
