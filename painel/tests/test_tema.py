"""Temas (Lua, Toca, auto) salvos no painel e a marca da EVI na página e na bandeja."""

import pytest

from painel import marca
from painel.bandeja import desenhar


def test_tema_padrao_auto_e_marca_na_pagina(pilha):
    html = pilha.cliente.get("/").text
    assert '<html lang="pt-BR" data-tema="auto">' in html
    assert 'class="marca neutra"' in html and 'class="contorno"' in html
    assert 'class="queixo"' not in html  # só a cabeça, sem a gola
    assert 'data-tema="lua"' in html and 'data-tema="toca"' in html
    assert 'style="' not in html  # a CSP só aceita o CSS do próprio painel


def test_salva_tema_e_volta_na_pagina(pilha, amb):
    r = pilha.cliente.post("/tema", headers=pilha.cabecalhos, json={"tema": "toca"})
    assert r.status_code == 204
    assert (amb.logs / "tema.txt").read_text(encoding="utf-8") == "toca"
    assert 'data-tema="toca">' in pilha.cliente.get("/").text
    assert 'aria-pressed="true">Toca' in pilha.cliente.get("/").text


@pytest.mark.parametrize("corpo", [{"tema": "branco"}, {"tema": 3}, {}, ["lua"]])
def test_tema_invalido(pilha, amb, corpo):
    assert pilha.cliente.post("/tema", headers=pilha.cabecalhos, json=corpo).status_code == 400
    assert not (amb.logs / "tema.txt").exists()


@pytest.mark.parametrize("cab", [
    {},
    {"Origin": "http://127.0.0.1:8090"},
    {"X-Painel-Token": "token-de-teste"},
    {"Origin": "http://evil.example", "X-Painel-Token": "token-de-teste"},
])
def test_tema_exige_origin_e_token(pilha, amb, cab):
    assert pilha.cliente.post("/tema", headers=cab, json={"tema": "lua"}).status_code == 403
    assert not (amb.logs / "tema.txt").exists()


def test_arquivo_de_tema_estranho_vira_auto(pilha, amb):
    amb.logs.mkdir(parents=True, exist_ok=True)
    (amb.logs / "tema.txt").write_text("<script>", encoding="utf-8")
    assert 'data-tema="auto">' in pilha.cliente.get("/").text


def test_bloco_evi_tem_a_marca_na_cor_do_estado(pilha):
    pilha.monitor.atualizar_rapido()
    html = pilha.cliente.get("/bloco/evi").text
    assert 'class="marca estado-' in html


def test_caminhos_da_marca():
    contorno = marca.pontos(marca.CONTORNO)
    assert len(contorno) > 50
    assert all(2 <= x <= 62 and 2 <= y <= 62 for x, y in contorno)
    ys = [y for _, y in contorno]
    assert abs((min(ys) + max(ys)) / 2 - 32) < 1  # cabeça centrada no quadro


@pytest.mark.parametrize("tipo", ["verde", "amarelo", "vermelho", "jogo", "andamento", "outro"])
def test_icone_da_bandeja(tipo):
    img = desenhar(tipo)
    assert img.size == (64, 64) and img.mode == "RGBA"
    cor = marca.CORES_ESTADO.get(tipo, marca.CORES_ESTADO["vermelho"])
    pixels = list(img.get_flattened_data())
    assert any(p[3] == 255 and abs(p[0] - cor[0]) < 8 and abs(p[1] - cor[1]) < 8 for p in pixels)
    assert img.getpixel((0, 63))[3] == 0  # canto vazio: é só o contorno
