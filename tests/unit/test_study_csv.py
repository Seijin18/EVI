import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

from services import study_csv as sc  # noqa: E402
from services import telegram_notify as tn  # noqa: E402
from services import send_result as sr  # noqa: E402

HEAD = "disciplina;data;inicio;fim;descricao;tipo;local;curso"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "study" / "grade_exemplo.csv"


def _csv(*rows, head=HEAD):
    return "\n".join([head, *rows]) + "\n"


def test_scn_study_01_valid_rows_and_end_before_start_error_with_line():
    rows = [f"Estat;{d:02d}/03/2026;08:00;10:00;;aula;;" for d in range(1, 7)]
    rows.append("Estat;07/03/2026;10:00;09:00;;aula;;")  # file line 8
    rows += [f"Estat;{d:02d}/04/2026;08:00;10:00;;aula;;" for d in range(1, 4)]
    res = sc.parse(_csv(*rows))
    assert len(res.rows) == 9
    assert res.errors == ["linha 8: fim antes do início"]


@pytest.mark.parametrize("delim", [";", ",", "\t"])
def test_delimiters_detected(delim):
    head = HEAD.replace(";", delim)
    res = sc.parse(_csv(delim.join(["Cálculo", "10/03/2026", "19:00", "21:00", "", "aula", "", ""]), head=head))
    assert res.delimiter == delim and not res.errors
    assert res.rows[0].discipline == "Cálculo"


def test_bom_crlf_bytes_and_accented_headers():
    text = "﻿disciplina;data;início;fim;descrição\r\nFísica;10/03/2026;19:00;21:00;Lab\r\n"
    res = sc.parse(text.encode("utf-8"))
    assert not res.errors
    assert res.rows[0].description == "Lab" and res.rows[0].start == "19:00"


def test_dates_both_formats_and_invalid():
    res = sc.parse(_csv("A;10/03/2026;08:00;09:00;;aula;;", "A;2026-03-11;08:00;09:00;;aula;;",
                        "A;31/02/2026;08:00;09:00;;aula;;", "A;ontem;08:00;09:00;;aula;;"))
    assert [r.date for r in res.rows] == [date(2026, 3, 10), date(2026, 3, 11)]
    assert len(res.errors) == 2
    assert res.errors[0].startswith("linha 4: data inválida")
    assert res.errors[1].startswith("linha 5: data inválida")


def test_times_validated():
    res = sc.parse(_csv("A;10/03/2026;25:00;26:00;;aula;;", "A;10/03/2026;8:05;9:00;;aula;;",
                        "A;11/03/2026;08:00;08:00;;aula;;", "A;12/03/2026;08:00;;;prova;;"))
    assert res.rows[0].start == "08:05"  # normalized
    assert "hora de início inválida" in res.errors[0]
    assert "fim igual ao início" in res.errors[1]
    assert "prova precisa de início e fim" in res.errors[2]


def test_kinds_and_unknown_kind_empty_discipline():
    res = sc.parse(_csv("A;10/03/2026;08:00;09:00;;festa;;", ";10/03/2026;08:00;09:00;;aula;;",
                        "A;11/03/2026;;;;entrega;;", "A;12/03/2026;08:00;09:00;;;;"))
    assert "tipo desconhecido" in res.errors[0]
    assert "disciplina vazia" in res.errors[1]
    assert [r.kind for r in res.rows] == ["entrega", "aula"]  # empty tipo defaults to aula


def test_errors_do_not_stop_valid_rows_and_never_raise():
    res = sc.parse(_csv("A;x;;;;aula;;", "B;10/03/2026;08:00;09:00;;aula;;"))
    assert len(res.rows) == 1 and len(res.errors) == 1
    for junk in (b"", b"\xff\xfe\x00bad", "só texto", "a;b\n1;2"):
        assert isinstance(sc.parse(junk).errors, list)


def test_missing_required_header_column():
    res = sc.parse("materia;dia\nA;10/03/2026\n")
    assert res.rows == [] and any("disciplina" in e for e in res.errors)


def test_duplicates_in_sheet_are_errors():
    res = sc.parse(_csv("Estat;10/03/2026;08:00;09:00;;aula;;", "  estat ;10/03/2026;08:00;10:00;;prova;;"))
    assert len(res.rows) == 1
    assert res.errors == ["linha 3: duplicada da linha 2 (mesma disciplina, data e início)"]


def test_limits():
    big = sc.parse(b"x" * (sc.MAX_BYTES + 1))
    assert big.errors and "grande demais" in big.errors[0]
    rows = [f"A;10/03/2026;{h:02d}:{m:02d};23:59;;aula;;" for h in range(0, 23) for m in range(0, 60, 1)]
    many = sc.parse(_csv(*(rows * 2)))  # 2760 rows, under 1 MB
    assert many.rows == [] and "linhas demais" in many.errors[0]


def test_stable_key():
    a = sc.parse(_csv("Metodologia;10/03/2026;19:00;21:00;x;aula;;")).rows[0]
    b = sc.parse(_csv("  metodologia ;2026-03-10;19:00;20:00;outra;prova;sala;")).rows[0]
    c = sc.parse(_csv("Metodologia;11/03/2026;19:00;21:00;x;aula;;")).rows[0]
    assert a.key == b.key  # description/end/kind don't move the key
    assert a.key != c.key  # a different date does
    assert a.key != sc.parse(_csv("Metodologia;10/03/2026;20:00;21:00;x;aula;;")).rows[0].key


def test_sem_aula_without_time_and_orphan_warning():
    ok = sc.parse(_csv("A;10/03/2026;08:00;09:00;;aula;;", "A;10/03/2026;;;;sem_aula;;"))
    assert not ok.errors and not ok.warnings and ok.rows[1].kind == "sem_aula"
    orphan = sc.parse(_csv("A;11/03/2026;;;;sem_aula;;"))
    assert not orphan.errors and "sem aula correspondente" in orphan.warnings[0]


def test_description_sanitized_and_discipline_normalized():
    long = "x" * 500
    res = sc.parse(_csv(f'  Teoria   da  Computação ;10/03/2026;08:00;09:00;"linha1\nlinha2\x07 {long}";aula;;'))
    r = res.rows[0]
    assert r.discipline == "Teoria da Computação"
    assert "\n" not in r.description and "\x07" not in r.description
    assert r.description.startswith("linha1 linha2 ") and len(r.description) == sc.MAX_DESC


def test_extra_columns_warn_and_bad_course():
    res = sc.parse(_csv("A;10/03/2026;08:00;09:00;;aula;;doutorado", head=HEAD + ";nota").replace(";doutorado", ";doutorado;9"))
    assert "colunas ignoradas: nota" in res.warnings[0]
    assert "curso desconhecido" in res.errors[0]


def test_model_parses_and_fixture_is_the_same():
    res = sc.parse(sc.modelo_csv())
    assert res.errors == [] and res.warnings == [] and res.delimiter == ";"
    assert {r.kind for r in res.rows} == {"aula", "prova", "entrega", "sem_aula"}
    assert FIXTURE.read_text(encoding="utf-8") == sc.modelo_csv()
    assert not sc.parse(FIXTURE.read_bytes()).errors


class _Resp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_send_document_multipart_no_network(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    seen = {}

    def fake(req, timeout=None):
        seen["url"], seen["data"], seen["ct"] = req.full_url, req.data, req.headers["Content-type"]
        return _Resp()

    monkeypatch.setattr(sr.urllib.request, "urlopen", fake)
    out = tn.send_document(42, "g.csv", "a;b\n".encode(), caption="oi")
    assert out and seen["url"].endswith("/bottok/sendDocument")
    assert seen["ct"].startswith("multipart/form-data; boundary=")
    assert b'name="chat_id"\r\n\r\n42' in seen["data"]
    assert b'filename="g.csv"' in seen["data"] and b"a;b\n" in seen["data"]
    assert b'name="caption"\r\n\r\noi' in seen["data"]


def test_send_document_failure_and_no_token(monkeypatch):
    monkeypatch.setattr(sr.time, "sleep", lambda _s: None)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert not tn.send_document(1, "g.csv", b"x")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")

    def boom(req, timeout=None):
        raise OSError("down")

    monkeypatch.setattr(sr.urllib.request, "urlopen", boom)
    assert not tn.send_document(1, "g.csv", b"x")  # never raises


def test_send_document_filename_sanitized(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    seen = {}
    monkeypatch.setattr(sr.urllib.request, "urlopen", lambda r, timeout=None: seen.update(d=r.data) or _Resp())
    tn.send_document(1, 'a"\r\nb.csv', b"x")
    assert b'filename="a_b.csv"' in seen["d"]
    with patch.object(tn, "post_with_retry") as p:  # token never appears in the body
        tn.send_document(1, "g.csv", b"x")
        assert b"tok" not in p.call_args.args[0].data


def test_sem_aula_at_the_same_start_is_not_a_duplicate_of_the_aula():
    res = sc.parse(
        "disciplina;data;inicio;fim;tipo\nMet;10/11/2026;08:00;10:00;aula\nMet;10/11/2026;08:00;;sem_aula\n"
    )
    assert not res.errors and len(res.rows) == 2 and res.rows[0].key != res.rows[1].key
