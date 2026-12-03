"""Executores de controle contra o script falso, o docker falso e a EVI falsa (itens 5 e 6)."""

import logging
import os
import threading

import pytest

from conftest import CHAVE, PS_PARADO
from painel.bandeja import Bandeja
from painel.controle import ESTADO_MUDOU, OCUPADO, Controle, Recusa
from painel.monitor import Monitor


def _pilha(amb):
    m = Monitor(amb.cfg)
    return m, Controle(amb.cfg, m)


def _bandeja(m, ctl, resposta=True):
    perguntas, avisos = [], []

    def confirmar(texto):
        perguntas.append(texto)
        return resposta

    b = Bandeja(m, ctl, abrir=lambda: None, sair=lambda: None, confirmar=confirmar,
                avisar=avisos.append)
    return b, perguntas, avisos


def _cmd_script(amb, *args):
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(amb.script_dir / "modo-jogo.ps1"), *args]


@pytest.mark.parametrize("acao,args", [("jogo", ["jogo"]), ("jogo_total", ["jogo", "-Total"])])
def test_modo_jogo_argumentos_exatos(amb, acao, args):
    m, ctl = _pilha(amb)
    p = ctl.pedir(acao)
    assert list(p.cmd) == _cmd_script(amb, *args)
    b, perguntas, _ = _bandeja(m, ctl)
    assert b.acionar(acao) == "iniciado"
    ctl.esperar(30)
    assert amb.args_script() == [" ".join(args)]
    assert ctl.ultima["resultado"] == "ok" and ctl.ultima["ok"]
    assert p.comando in perguntas[0]


def test_volta_argumentos_exatos(amb):
    amb.modo_jogo(True)
    m, ctl = _pilha(amb)
    assert list(ctl.pedir("volta").cmd) == _cmd_script(amb, "volta")
    b, _, _ = _bandeja(m, ctl)
    assert b.acionar("volta") == "iniciado"
    ctl.esperar(30)
    assert amb.args_script() == ["volta"]


def test_nao_nada_roda(amb):
    m, ctl = _pilha(amb)
    b, perguntas, _ = _bandeja(m, ctl, resposta=False)
    for acao in ("jogo", "jogo_total", "evi"):
        assert b.acionar(acao) == "cancelado"
    assert len(perguntas) == 3
    assert amb.args_script() == []
    assert not [c for c in amb.chamadas_docker() if c["args"][0] == "compose"]
    assert ctl.ultima is None and not ctl.ocupado


def test_falha_com_codigo_de_saida(amb, caplog):
    (amb.script_dir / "codigo.txt").write_text("3", encoding="utf-8")
    m, ctl = _pilha(amb)
    with caplog.at_level(logging.INFO, logger="painel"):
        ctl.executar(ctl.pedir("jogo"))
        ctl.esperar(30)
    assert ctl.ultima["resultado"] == "falha: código de saída 3" and not ctl.ultima["ok"]
    assert "falha: código de saída 3" in caplog.text
    assert (amb.logs / "acoes.log").exists()


def test_segunda_execucao_simultanea_recusada(amb):
    (amb.script_dir / "dormir.txt").write_text("1500", encoding="utf-8")
    m, ctl = _pilha(amb)
    p1 = ctl.pedir("jogo")
    p2 = ctl.pedir("jogo_total")
    ctl.executar(p1)
    assert ctl.ocupado and ctl.em_andamento["rotulo"] == "Modo jogo (pausar a EVI)"
    with pytest.raises(Recusa) as e:
        ctl.executar(p2)
    assert e.value.msg == OCUPADO and e.value.codigo == 409
    with pytest.raises(Recusa):
        ctl.pedir("evi")  # bloqueia também o iniciar/reiniciar
    assert not any(ctl.habilitadas(False).values())
    ctl.esperar(30)
    assert amb.args_script() == ["jogo"]


# ---------------------------------------------------------------- tabela A–D


def test_estado_a_modo_jogo(amb):
    amb.modo_jogo(True)
    m, ctl = _pilha(amb)
    p = ctl.pedir("evi")
    assert (p.estado, p.rotulo) == ("A", "Iniciar a EVI (sai do modo jogo)")
    assert list(p.cmd) == _cmd_script(amb, "volta") and p.cwd is None


def test_estado_b_docker_parado(amb):
    amb.docker(info=1)
    m, ctl = _pilha(amb)
    p = ctl.pedir("evi")
    assert (p.estado, p.rotulo) == ("B", "Iniciar a EVI (abre o Docker)")
    assert list(p.cmd) == _cmd_script(amb, "volta")


def test_estado_c_api_parada(amb):
    amb.docker(ps=PS_PARADO)
    m, ctl = _pilha(amb)
    p = ctl.pedir("evi")
    assert (p.estado, p.rotulo) == ("C", "Iniciar a EVI")
    assert list(p.cmd) == _cmd_script(amb, "volta")


def test_estado_c_roda_volta(amb):
    amb.docker(ps=PS_PARADO)
    m, ctl = _pilha(amb)
    b, perguntas, _ = _bandeja(m, ctl)
    assert b.acionar("evi") == "iniciado"
    ctl.esperar(30)
    assert amb.args_script() == ["volta"]
    assert perguntas[0].startswith("Iniciar a EVI\n")


def test_estado_d_reinicia(amb):
    m, ctl = _pilha(amb)
    p = ctl.pedir("evi")
    assert (p.estado, p.rotulo) == ("D", "Reiniciar a EVI")
    b, perguntas, _ = _bandeja(m, ctl)
    assert b.acionar("evi") == "iniciado"
    ctl.esperar(30)
    restart = [c for c in amb.chamadas_docker() if c["args"][:1] == ["compose"]]
    assert len(restart) == 1
    assert restart[0]["args"] == ["compose", "restart"]  # sem perfil e sem nome de serviço
    assert os.path.normcase(restart[0]["cwd"]) == os.path.normcase(str(amb.evi))
    assert perguntas[0].startswith("Reiniciar a EVI\n") and "compose restart" in perguntas[0]
    assert ctl.ultima["resultado"] == "ok"
    assert amb.args_script() == []


def test_estado_mudou_depois_do_sim(amb):
    m, ctl = _pilha(amb)
    p = ctl.pedir("evi")
    assert p.estado == "D"
    amb.docker(ps=PS_PARADO)  # a API parou enquanto a caixa estava aberta
    with pytest.raises(Recusa) as e:
        ctl.executar(p)
    assert e.value.msg == ESTADO_MUDOU
    assert not [c for c in amb.chamadas_docker() if c["args"][:1] == ["compose"]]
    assert amb.args_script() == []


def test_estado_mudou_na_bandeja(amb):
    m, ctl = _pilha(amb)
    avisos = []

    def confirmar(texto):
        amb.modo_jogo(True)  # o modo jogo ligou por fora enquanto a caixa estava aberta
        return True

    b = Bandeja(m, ctl, abrir=lambda: None, sair=lambda: None, confirmar=confirmar, avisar=avisos.append)
    assert b.acionar("jogo") == ESTADO_MUDOU
    assert avisos == [ESTADO_MUDOU]
    assert amb.args_script() == []


def test_bloqueio_mutuo_nos_dois_sentidos(amb):
    amb.docker(dormir_restart=1.5)
    m, ctl = _pilha(amb)
    ctl.executar(ctl.pedir("evi"))  # reiniciar em andamento
    with pytest.raises(Recusa):
        ctl.pedir("jogo")
    ctl.esperar(30)
    (amb.script_dir / "dormir.txt").write_text("1500", encoding="utf-8")
    ctl.executar(ctl.pedir("jogo"))  # modo jogo em andamento
    with pytest.raises(Recusa):
        ctl.pedir("evi")
    ctl.esperar(30)


# ---------------------------------------------------------------- resultado do reiniciar


def _reiniciar(amb):
    m, ctl = _pilha(amb)
    ctl.executar(ctl.pedir("evi"))
    ctl.esperar(30)
    return ctl.ultima


def test_reiniciar_ok(amb):
    assert _reiniciar(amb)["resultado"] == "ok"


def test_reiniciar_degradada(amb):
    m, ctl = _pilha(amb)
    p = ctl.pedir("evi")
    amb.evi_falsa.status = "degraded"
    amb.evi_falsa.checks["whatsapp"]["ok"] = False
    ctl.executar(p)
    ctl.esperar(30)
    assert ctl.ultima["resultado"] == "voltou com problema: whatsapp"


def test_reiniciar_evi_nao_respondeu(amb):
    m, ctl = _pilha(amb)
    p = ctl.pedir("evi")
    amb.evi_falsa.responde = False
    ctl.executar(p)
    ctl.esperar(30)
    assert ctl.ultima["resultado"] == "falha: EVI não respondeu"


def test_reiniciar_codigo_de_saida(amb):
    amb.docker(restart=2)
    assert _reiniciar(amb)["resultado"] == "falha: código de saída 2"


def test_reiniciar_tempo_esgotado(amb):
    amb.docker(dormir_restart=20)  # o timeout de teste é 3 s
    assert _reiniciar(amb)["resultado"] == "falha: tempo esgotado"


# ---------------------------------------------------------------- ambiente do filho


def test_ambiente_do_filho_sem_chave(amb, monkeypatch):
    monkeypatch.setenv("EVI_API_KEY", CHAVE)  # mesmo que esteja no ambiente do painel
    m, ctl = _pilha(amb)
    ctl.executar(ctl.pedir("evi"))
    ctl.esperar(30)
    ctl.executar(ctl.pedir("jogo"))
    ctl.esperar(30)
    for c in amb.chamadas_docker():
        assert not c["env_tem_chave"] and CHAVE not in c["env_valores"]
    env_script = (amb.script_dir / "env.txt").read_text(encoding="utf-8-sig")
    assert CHAVE not in env_script and env_script.strip() == "chave="


def test_sair_com_acao_em_andamento_pede_confirmacao(amb):
    m, ctl = _pilha(amb)
    saiu = threading.Event()
    respostas = []
    b = Bandeja(m, ctl, abrir=lambda: None, sair=saiu.set,
                confirmar=lambda t: respostas.append(t) or False, avisar=lambda t: None)
    ctl.em_andamento = {"acao": "evi", "rotulo": "Reiniciar a EVI", "hora": "10:00"}
    assert b.pedir_saida() is False and not saiu.is_set()
    assert "continua rodando" in respostas[0]
    ctl.em_andamento = None
    assert b.pedir_saida() is True and saiu.is_set()
