"""SCN-STUDY-02 — re-import diff, report and persisted confirmations (pure logic)."""

import sys
from datetime import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import study, study_csv  # noqa: E402

CSV = (
    "disciplina;data;inicio;fim;descricao;tipo;local\n"
    "Metodologia;03/11/2026;19:00;21:00;Revisão;aula;Sala 1\n"
    "Estatística;04/11/2026;08:00;10:00;P1;prova;Sala 2\n"
    "Cálculo;05/11/2026;19:00;21:00;Limites;aula;Sala 3\n"
)


def _rows(text=CSV):
    res = study_csv.parse(text)
    assert not res.errors
    return res.rows


def _stored(rows, status="published"):
    return [
        {"key": r.key, "date": r.date, "start_time": time.fromisoformat(r.start),
         "end_time": time.fromisoformat(r.end), "discipline": r.discipline, "kind": r.kind,
         "description": r.description, "location": r.location,
         "row_hash": study.hash_of_row(r), "status": status, "event_id": "ev-" + r.key}
        for r in rows
    ]


def test_first_import_creates_everything():
    plan = study.plan_import(_rows(), [])
    assert len(plan.create) == 3 and not (plan.update or plan.remove or plan.unchanged)


def test_identical_reimport_has_no_effect():
    rows = _rows()
    plan = study.plan_import(rows, _stored(rows))
    assert not plan.has_effect and len(plan.unchanged) == 3


def test_scn_study_02_moved_class_updates_and_missing_is_only_listed():
    stored = _stored(_rows())
    # Metodologia ends later (description/end change) and Cálculo row is gone
    new = CSV.replace("19:00;21:00;Revisão", "19:00;20:00;Revisão").split("\n")
    new = [ln for ln in new if not ln.startswith("Cálculo")]
    plan = study.plan_import(_rows("\n".join(new)), stored)
    assert [r.discipline for r in plan.update] == ["Metodologia"]
    assert plan.update[0].key == stored[0]["key"], "same key: updated in place, not recreated"
    assert [s["discipline"] for s in plan.remove] == ["Cálculo"]
    assert not plan.create
    # the plan only lists; nothing in it deletes anything
    assert "perguntar" in study.report_text(plan)


def test_start_change_is_a_new_key_and_old_one_is_listed_for_removal():
    rows = _rows()
    moved = CSV.replace("Cálculo;05/11/2026;19:00;21:00", "Cálculo;05/11/2026;20:00;22:00")
    plan = study.plan_import(_rows(moved), _stored(rows))
    assert [r.discipline for r in plan.create] == ["Cálculo"]
    assert [s["discipline"] for s in plan.remove] == ["Cálculo"]


def test_removed_status_session_that_returns_is_created_and_is_not_listed_again():
    rows = _rows()
    stored = _stored(rows)
    stored[2]["status"] = "removed"
    assert [r.key for r in study.plan_import(rows, stored).create] == [rows[2].key]
    plan = study.plan_import(rows[:2], stored)
    assert plan.remove == []


def test_key_is_stable_across_case_accent_and_non_key_fields():
    a = study_csv.parse(CSV).rows[0]
    b = study_csv.parse(CSV.replace("Metodologia", "METODOLOGIA").replace("Revisão", "outra")).rows[0]
    assert a.key == b.key and study.hash_of_row(a) != study.hash_of_row(b)


def test_clashes_only_between_timed_aula_or_prova_same_day():
    text = (
        "disciplina;data;inicio;fim;tipo\n"
        "A;03/11/2026;19:00;21:00;aula\n"
        "B;03/11/2026;20:00;22:00;prova\n"
        "C;03/11/2026;22:00;23:00;aula\n"       # touches B end: not a clash
        "D;03/11/2026;;;entrega\n"             # no time
        "E;04/11/2026;19:00;21:00;aula\n"       # other day
    )
    plan = study.plan_import(_rows(text), [])
    pairs = {(c.a, c.b) for c in plan.clashes}
    assert pairs == {("A", "B")}
    rep = study.report_text(plan)
    assert "Choques de horário: 1" in rep and "A 19:00 x B 20:00" in rep


def test_report_counts_and_does_not_leak_description_or_control_chars():
    secret = "SEGREDO-" + "x" * 150
    evil = "\"Disc\nIPLINA\x1b[31m" + "y" * 100 + "\""
    text = f"disciplina;data;inicio;fim;descricao\n{evil};03/11/2026;19:00;21:00;{secret}\n"
    rows = _rows(text)
    stored = _stored(rows)
    plan = study.plan_import([], stored)  # session vanished -> listed with its name
    plan.create = rows
    rep = study.report_text(plan, errors=["linha 7: fim antes do início"], warnings=["w"])
    assert "SEGREDO" not in rep
    assert "\x1b" not in rep and "\r" not in rep
    assert all(len(ln) < 200 for ln in rep.splitlines())
    assert "Erros: 1" in rep and "linha 7" in rep
    assert "1 novas, 0 alteradas, 1 a remover (perguntar), 0 sem mudança" in rep


def test_sanitize_name_limits_and_strips():
    s = study.sanitize_name("a\nb\x00c" + "z" * 100)
    assert "\n" not in s and "\x00" not in s and len(s) <= 60


def test_pending_ids_fit_callback_data_and_are_unique():
    ids = {study.new_pending("study_publish", {}, "1", 60).id for _ in range(200)}
    assert len(ids) == 200
    for i in ids:
        assert len(study.callback_data("y", i).encode()) <= 64
        assert study.callback_data("n", i).startswith("s1:n:")


def test_store_and_consume_use_the_injected_db():
    calls = []

    class FakeDb:
        def create_study_pending(self, *a):
            calls.append(("create", a))

        def consume_study_pending(self, pid, chat):
            calls.append(("consume", pid, chat))
            return {"kind": "k", "payload": {}}

    p = study.new_pending("study_remove", {"keys": ["a"]}, "42", study.TTL_REMOVE)
    assert study.store_pending(p, FakeDb()) == p.id
    assert study.consume_pending(p.id, "42", FakeDb()) == {"kind": "k", "payload": {}}
    assert calls[0] == ("create", (p.id, "study_remove", {"keys": ["a"]}, "42", 86400))
