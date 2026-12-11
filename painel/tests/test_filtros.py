"""Filtros das tabelas, o ícone da janela e a marca dourada no topo."""

import re

import pytest
from PIL import Image

from painel import marca
from painel.app import _icone_janela

PROPOSTAS = """# Propostas

## P1 Preparo único do PowerShell — proposta
## P2 Outra coisa — observando
## P3 Já resolvida — feita
"""


def test_melhorias_tem_filtro_por_status(pilha, amb):
    (amb.cfg.orq_dir / "melhorias" / "propostas.md").write_text(PROPOSTAS, encoding="utf-8")
    html = pilha.cliente.get("/bloco/melhorias").text
    assert 'aria-label="Filtrar por status"' in html
    chips = re.findall(r'data-filtrar="([^"]*)"[^>]*>([^<]+)<span class="sub">(\d+)</span>', html)
    assert [(v, n) for v, _, n in chips] == [("", "3"), ("@aberto", "2"), ("feita", "1"),
                                            ("observando", "1"), ("proposta", "1")]
    assert '<tr data-valor="proposta" data-aberto="1">' in html
    assert '<tr data-valor="feita">' in html  # feita não conta como em aberto


def test_sem_filtro_quando_so_ha_um_valor(pilha):
    html = pilha.cliente.get("/bloco/notificacoes").text  # todas com a mesma origem
    assert "data-filtrar" not in html
    assert 'data-valor="orquestrador"' in html


def test_filtro_das_missoes(pilha):
    html = pilha.cliente.get("/bloco/missoes").text
    assert 'data-filtrar=""' in html and "<tr data-valor=" in html


def test_marca_do_topo_em_dourado():
    css = (marca.__file__.replace("marca.py", "static/painel.css"))
    texto = open(css, encoding="utf-8").read()
    assert ".marca-caixa .marca .contorno { stroke: var(--destaque); }" in texto


def test_icone_da_janela(tmp_path):
    caminho = _icone_janela(tmp_path / "logs")
    assert caminho is not None and caminho.name == "evi.ico"
    ico = Image.open(caminho)
    assert {(16, 16), (32, 32), (256, 256)} <= set(ico.info["sizes"])
    ico.size = (32, 32)
    img = ico.convert("RGBA")
    assert img.getpixel((0, 0))[3] == 0  # canto fora do disco
    assert any(abs(p[0] - 242) < 10 and abs(p[1] - 193) < 10 and p[3] > 200
               for p in img.get_flattened_data())  # traço dourado


@pytest.mark.parametrize("tamanho", [24, 32, 48, 256])
def test_icone_segue_o_topo_aro_e_folga(tamanho):
    """Aro dourado na borda e uma faixa escura entre ele e a cabeça (as orelhas não encostam)."""
    img = marca.desenhar_app(tamanho)
    meio = tamanho / 2

    def dourado(p):
        return p[3] > 200 and p[0] > 150 and p[1] > 110 and p[2] < 120

    na_faixa, no_aro = [], []
    for y in range(tamanho):
        for x in range(tamanho):
            dist = ((x + 0.5 - meio) ** 2 + (y + 0.5 - meio) ** 2) ** 0.5 / meio
            p = img.getpixel((x, y))
            if 0.74 <= dist <= 0.86:
                na_faixa.append(dourado(p))
            elif 0.94 <= dist <= 0.98:
                no_aro.append(dourado(p))
    assert not any(na_faixa)
    assert sum(no_aro) / len(no_aro) > 0.9
