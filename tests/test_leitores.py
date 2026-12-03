from datetime import date
from pathlib import Path

import pytest

from painel import leitores


def test_dia(amb):
    tarefas = leitores.dia(amb.cfg)
    assert [t["num"] for t in tarefas] == [1, 2]
    assert tarefas[0] == {"num": 1, "titulo": "Corrigir o build", "status": "rodando", "precisa": ""}
    assert tarefas[1]["status"] == "esperando-você"
    assert tarefas[1]["precisa"] == "aprovar o merge"


def test_dia_sem_registro(amb):
    assert leitores.dia(amb.cfg, date(2001, 1, 1)) is None


def test_missoes(amb):
    ms = leitores.missoes(amb.cfg)
    assert [m["id"] for m in ms] == ["2026-12-01-alfa", "2026-12-02-beta"]
    alfa, beta = ms
    assert (alfa["fase"], alfa["status"], alfa["precisa_voce"]) == ("execução", "rodando", False)
    assert beta["precisa_voce"] and beta["precisa"] == "responder rodada 2"
    assert leitores.missoes_precisam(amb.cfg) == 1


def test_missao_docs(amb):
    d = leitores.missao_docs(amb.cfg, "2026-12-01-alfa")
    assert d["docs"]["spec.md"].startswith("# Spec alfa")
    assert d["docs"]["perguntas.md"] is None
    assert d["progresso"][0]["etapa"] == "E1"
    for ruim in ("..", "../evi", "2026-12-01-alfa/../..", "nao-existe", ""):
        assert leitores.missao_docs(amb.cfg, ruim) is None


def test_propostas(amb):
    ps = leitores.propostas(amb.cfg)
    assert ps == [{"num": 1, "titulo": "Preparo único do PowerShell", "status": "proposta"},
                  {"num": 2, "titulo": "Outra coisa", "status": "observando"}]


def test_notify_jsonl(amb):
    ns = leitores.notificacoes(amb.cfg, 20)
    assert len(ns) == 3
    assert ns[0]["chars"] == 30  # mais recente primeiro
    assert ns[0]["hora"] == "03/12 09:00"  # 12:00 UTC no fuso de São Paulo
    assert ns[0]["entregue"] == "sim" and ns[0]["origem"] == "orquestrador"
    assert len(leitores.notificacoes(amb.cfg, 2)) == 2


def test_api_tools_jsonl(amb):
    linhas = leitores.api_tools(amb.cfg, 10)
    assert len(linhas) == 10
    assert linhas[0]["ms"] == 14 and linhas[0]["rota"] == "/run-task"
    assert set(linhas[0]) == {"hora", "rota", "status", "ms"}


def test_jsonl_com_linha_ruim(amb):
    f = amb.evi / "logs" / "notify.jsonl"
    f.write_text(f.read_text(encoding="utf-8") + "não é json\n[1,2]\n", encoding="utf-8")
    assert len(leitores.notificacoes(amb.cfg)) == 3


def test_monitor_json_com_bom(amb):
    raw = (amb.orq / "pc" / "estado" / "monitor.json").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    dt = leitores.monitor(amb.cfg)
    assert (dt.day, dt.hour, dt.minute, dt.second) == (3, 0, 0, 5)


def test_modo_jogo_ausente_e_presente(amb):
    assert leitores.modo_jogo(amb.cfg) is None
    amb.modo_jogo(True, total=True)
    mj = leitores.modo_jogo(amb.cfg)
    assert mj["total"] is True and leitores.fmt_hora(mj["desde"], False) == "14:32"
    amb.modo_jogo(False)
    assert leitores.modo_jogo(amb.cfg) is None


def test_eventos_csv_ausente_e_presente(amb):
    assert leitores.eventos(amb.cfg) == []
    f = amb.orq / "pc" / "estado" / "eventos.csv"
    f.write_text('"quando";"evento";"ram"\r\n"02/12 10:00:00";"WHEA 19: erro de hardware corrigido";"12 GB livres"\r\n'
                 '"03/12 11:00:00";"tela azul 0x0000001a";"3 GB livres"\r\n', encoding="utf-8-sig")
    ev = leitores.eventos(amb.cfg)
    assert ev[0]["evento"] == "tela azul 0x0000001a" and len(ev) == 2


@pytest.mark.parametrize("nome", ["evolution_webhook.jsonl", "telegram.jsonl"])
def test_recusa_arquivo_proibido(amb, nome):
    caminho = amb.evi / "logs" / nome
    caminho.write_text("segredo", encoding="utf-8")
    assert not leitores.permitido(caminho, amb.cfg)
    with pytest.raises(leitores.ArquivoProibido):
        leitores._ler_texto(caminho, amb.cfg)


def test_recusa_pastas_proibidas(amb):
    for rel in ("EVI_WORKSPACE/x.md", "data/contact_memory/a.json", ".env"):
        assert not leitores.permitido(amb.evi / rel, amb.cfg)
    assert not leitores.permitido(Path(r"C:\Projetos\evi-leitor\CLAUDE.md"))
    assert leitores.permitido(amb.evi / "logs" / "notify.jsonl", amb.cfg)


def test_parse_ts():
    assert leitores.parse_ts("2026-12-03T00:00:05.3650153-03:00").second == 5
    assert leitores.parse_ts("lixo") is None
    assert leitores.parse_ts(None) is None
