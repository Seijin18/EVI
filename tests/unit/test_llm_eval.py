"""Offline tests for the promise LLM evaluator (fake run_structured, fictitious data)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from services import llm_structured
from testing.llm_eval import promise as ev


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    """The evaluator CLI loads .env into os.environ; keep that out of other tests."""
    import os

    snapshot = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(snapshot)


def _llm(promise: bool, what: str = "", quando: str = "", done: bool = False) -> dict:
    return {"pedido": "", "usuario_se_compromete": promise, "what": what, "quando": quando, "done": done}


def _case(expect: dict, message: str = "te mando a proposta amanhã", kind: str = "synthetic") -> dict:
    ref = datetime(2026, 10, 12, 14, 0, tzinfo=ev._tz())
    return ev._case("T1", kind, "Ana", ref, message, [], [], expect)


# ---------------------------------------------------------------- scoring


def test_interpret_matches_evaluate_promise_rules():
    ref = datetime(2026, 10, 12, 14, 0, tzinfo=ev._tz())
    out = ev.interpret(_llm(True, "mandar a proposta", "amanhã"), "x", ref)
    assert out["is_promise"] and out["title"] == "Mandar a proposta" and out["due"] == "2026-10-13"
    assert ev.interpret(_llm(True, "avisar"), "x", ref)["is_promise"] is False  # generic verb
    assert ev.interpret(_llm(False), "x", ref)["title"] == ""


def test_score_true_positive_with_keywords_and_due():
    case = _case({"store": True, "what": ["proposta"], "due": "2026-10-13"})
    res = ev.interpret(_llm(True, "Mandar a PROPOSTA", "amanhã"), case["message"], case["ref"])
    row = ev.score(case, res)
    assert row["ok"] and not row["fp"] and not row["fn"]


def test_title_keywords_are_accent_insensitive():
    case = _case({"store": True, "what": ["orcamento"]})
    res = ev.interpret(_llm(True, "Mandar o orçamento"), case["message"], case["ref"])
    assert ev.score(case, res)["what_ok"]
    bad = ev.interpret(_llm(True, "Mandar a fatura"), case["message"], case["ref"])
    row = ev.score(case, bad)
    assert not row["what_ok"] and row["cls_ok"] and not row["ok"]


def test_wrong_due_fails():
    case = _case({"store": True, "what": ["proposta"], "due": "2026-10-14"})
    res = ev.interpret(_llm(True, "Mandar a proposta", "amanhã"), case["message"], case["ref"])
    row = ev.score(case, res)
    assert not row["due_ok"] and not row["ok"]


def test_false_positive_and_false_negative():
    fp = ev.score(_case({"store": False}), ev.interpret(_llm(True, "Mandar x"), "m", datetime(2026, 10, 12, tzinfo=ev._tz())))
    assert fp["fp"] and not fp["fn"] and not fp["ok"]
    fn = ev.score(_case({"store": True}), ev.interpret(_llm(False), "m", datetime(2026, 10, 12, tzinfo=ev._tz())))
    assert fn["fn"] and not fn["fp"]


def test_done_promise_is_not_stored():
    case = _case({"store": False})
    res = ev.interpret(_llm(True, "Passar o contato", done=True), case["message"], case["ref"])
    assert ev.score(case, res)["ok"]


def test_llm_failure_counts_as_invalid_not_stored():
    row = ev.score(_case({"store": True}), None)
    assert not row["valid"] and row["fn"]


# ---------------------------------------------------------------- loading


def test_synthetic_yaml_loads_30_cases():
    cases = ev.load_synthetic()
    assert len(cases) == 30
    assert len({c["id"] for c in cases}) == 30
    assert all("store" in c["expect"] for c in cases)
    assert all(c["kind"] == "synthetic" for c in cases)


def test_build_prompt_is_v4_with_context():
    case = next(c for c in ev.load_synthetic() if c["id"].startswith("S01"))
    prompt = ev.build_prompt(case)
    assert "usuario_se_compromete" in prompt and "Pode deixar" in prompt and "orçamento até sexta" in prompt


# ---------------------------------------------------------------- privacy


def _real_file(tmp_path, expect=None) -> Path:
    path = tmp_path / "real.json"
    path.write_text(json.dumps([{
        "id": "R1", "contact": "Zeca", "message": "te mando a planilha amanhã", "ts": "2026-10-12T14:00:00-03:00",
        "before": [{"ts": "2026-10-12T13:55:00-03:00", "me": False, "text": "manda a planilha?"}],
        "after": [], "expect": expect if expect is not None else {"store": True, "what": ["planilha"]},
    }]))
    return path


def test_gemini_never_gets_real_cases(tmp_path):
    cases, notes = ev.select_cases("all", "gemini", allow_cloud_real=True, real_path=_real_file(tmp_path))
    assert {c["kind"] for c in cases} == {"synthetic"}
    assert "real cases skipped (gemini)" in notes


def test_openrouter_real_requires_flag(tmp_path):
    path = _real_file(tmp_path)
    cases, notes = ev.select_cases("all", "openrouter", real_path=path)
    assert {c["kind"] for c in cases} == {"synthetic"} and any("skipped" in n for n in notes)
    cases, _ = ev.select_cases("all", "openrouter", allow_cloud_real=True, real_path=path)
    assert "real" in {c["kind"] for c in cases}


def test_ollama_runs_real_cases(tmp_path):
    cases, _ = ev.select_cases("real", "ollama", real_path=_real_file(tmp_path))
    assert [c["kind"] for c in cases] == ["real"]


def test_gemini_run_never_calls_llm_with_real_prompt(monkeypatch, tmp_path):
    seen: list[str] = []

    def fake(task, prompt, schema, **kw):
        seen.append(prompt)
        return _llm(False)

    monkeypatch.setattr(llm_structured, "run_structured", fake)
    out: list[str] = []
    ev.run("all", "gemini", ["m"], real_path=_real_file(tmp_path), out=out.append, min_accuracy=0.0)
    assert seen and not any("planilha" in p for p in seen)
    assert any("real cases skipped (gemini)" in line for line in out)


# ---------------------------------------------------------------- run + gate


def _oracle(monkeypatch, correct: bool):
    """Fake LLM answering from the YAML expectations (or always the opposite)."""
    by_prompt = {ev.build_prompt(c): c["expect"] for c in ev.load_synthetic()}

    def fake(task, prompt, schema, *, provider=None, models=None):
        assert task == "promise" and provider == "openrouter"
        exp = by_prompt[prompt]
        promise = exp["store"] == correct
        return _llm(promise, (exp.get("what") or ["tarefa"])[0] if promise else "")

    monkeypatch.setattr(llm_structured, "run_structured", fake)


def test_threshold_gate_fails_below_min_accuracy(monkeypatch):
    _oracle(monkeypatch, correct=False)
    out: list[str] = []
    assert ev.run("synthetic", "openrouter", ["m1"], out=out.append) == 1
    assert any("GATE FAILED" in line for line in out)
    assert any(line.lstrip().startswith("FAIL") for line in out)  # failed cases are listed


def test_threshold_gate_passes_and_min_accuracy_is_overridable(monkeypatch):
    _oracle(monkeypatch, correct=True)
    out: list[str] = []
    rc = ev.run("synthetic", "openrouter", ["m1"], out=out.append)
    report = [line for line in out if line.startswith("openrouter:m1")]
    assert report and "accuracy=" in report[0] and "p50=" in report[0]
    assert rc == 0, out
    _oracle(monkeypatch, correct=False)
    assert ev.run("synthetic", "openrouter", ["m1"], min_accuracy=0.0, out=lambda _s: None) == 0


def test_main_exit_code_and_flags(monkeypatch):
    _oracle(monkeypatch, correct=False)
    assert ev.main(["promise", "--model", "a,b", "--min-accuracy", "0.0"]) == 0
    assert ev.main(["promise", "--model", "a", "--min-accuracy", "0.99"]) == 1


# ---------------------------------------------------------------- import-prior


def test_import_prior_converts_formats(tmp_path):
    src = tmp_path / "prior"
    src.mkdir()
    (src / "real_scan.json").write_text(json.dumps([
        {"chat": "x", "contact": "Bia", "message": "te mando o link", "ts": "2026-10-09T11:50:04+00:00",
         "context": [{"ts": "2026-10-09T11:45:30+00:00", "me": False, "text": "manda o link?"}],
         "after": [{"ts": "2026-10-09T11:52:00+00:00", "me": True, "text": "pronto"},
                   {"ts": "2026-10-09T13:52:00+00:00", "me": True, "text": "tarde demais"}]},
    ]))
    (src / "real_promises.json").write_text(json.dumps([
        {"id": 48, "contact": "Caio", "message": "já te falo", "ts": "2026-10-09 11:50:04.242625+00",
         "context": [], "after": [], "found": True},
        {"id": 49, "contact": "Dani", "message": "x", "ts": "2026-10-09T11:50:04+00:00",
         "context": [], "after": [], "found": False},
    ]))
    (src / "real_labels.yaml").write_text(yaml.safe_dump({
        "R00": {"store": True, "what": ["link"]}, "P48": {"store": False}, "P49": {"store": False},
    }))
    dest = tmp_path / "out" / "promise_real.json"
    n, skipped = ev.import_prior(src, dest)
    assert (n, skipped) == (2, 1)  # P49 was not found
    data = json.loads(dest.read_text())
    assert {c["id"] for c in data} == {"R00", "P48"}
    cases = ev.load_real(dest)
    r00 = next(c for c in cases if c["id"] == "R00")
    assert r00["expect"] == {"store": True, "what": ["link"]}
    assert len(r00["before"]) == 1 and len(r00["after"]) == 1  # 30 min window applied at load
    assert next(c for c in cases if c["id"] == "P48")["expect"] == {"store": False}


# ---------------------------------------------------------------- contact-knowledge evaluator

from testing.llm_eval import contact_knowledge as kev  # noqa: E402


def _kn_oracle(monkeypatch, correct: bool):
    """Fake CONTACT_KNOWLEDGE LLM answering from YAML expectations (or breaking them)."""
    by_prompt = {kev.build_prompt(c): c for c in kev.load_synthetic()}

    def fake(task, prompt, schema, *, provider=None, models=None):
        assert task == "CONTACT_KNOWLEDGE" and provider == "openrouter"
        c = by_prompt[prompt]
        exp = c["expect"]
        day = sorted(c["dates"])[0]
        if not correct:
            # invent a fact for every case: breaks max_facts/forbid/expect.facts of most cases
            return {"add": [{"fact": "deve R$ 5000 e tem reunião", "date": day}], "remove": [], "open": []}
        add = [{"fact": g[0], "date": day} for g in exp.get("facts", [])]
        opened = [{"item": g[0], "date": day} for g in exp.get("open", [])]
        remove = [f"F{i}" for i in range(1, len(c["facts"]) + 1)] if exp.get("forbid_facts") else []
        return {"add": add, "remove": remove, "open": opened}

    monkeypatch.setattr(llm_structured, "run_structured", fake)


def test_knowledge_synthetic_yaml_loads_8_cases():
    cases = kev.load_synthetic()
    assert len(cases) == 8
    assert all(c["messages"] and c["expect"] is not None for c in cases)


def test_knowledge_gate_passes_with_oracle(monkeypatch):
    _kn_oracle(monkeypatch, correct=True)
    out: list[str] = []
    rc = kev.run("synthetic", "openrouter", ["m1"], out=out.append)
    assert rc == 0, out
    assert any(l.startswith("openrouter:m1: synthetic ok=8/8") for l in out)


def test_knowledge_gate_fails_below_min_accuracy(monkeypatch):
    _kn_oracle(monkeypatch, correct=False)
    out: list[str] = []
    assert kev.run("synthetic", "openrouter", ["m1"], out=out.append) == 1
    assert any("GATE FAILED" in l for l in out) and any(l.lstrip().startswith("FAIL") for l in out)
    assert kev.run("synthetic", "openrouter", ["m1"], min_accuracy=0.0, out=lambda _s: None) == 0


def test_knowledge_invalid_answer_counts_as_failure(monkeypatch):
    monkeypatch.setattr(llm_structured, "run_structured", lambda *a, **k: None)
    out: list[str] = []
    assert kev.run("synthetic", "openrouter", ["m1"], out=out.append) == 1
    assert "json=0%" in out[0]


def test_knowledge_report_is_per_model(monkeypatch):
    _kn_oracle(monkeypatch, correct=True)
    out: list[str] = []
    kev.run("synthetic", "openrouter", ["m1", "m2"], out=out.append)
    assert [l.split(":")[1] for l in out if l.startswith("openrouter:")] == ["m1", "m2"]


def test_knowledge_main_exit_code_and_flags(monkeypatch):
    _kn_oracle(monkeypatch, correct=False)
    assert kev.main(["contact-knowledge", "--model", "a", "--min-accuracy", "0.0"]) == 0
    assert kev.main(["contact-knowledge", "--model", "a", "--min-accuracy", "0.99"]) == 1


def test_cli_dispatches_contact_knowledge_and_promise(monkeypatch):
    from testing import cli

    seen = []
    monkeypatch.setattr(kev, "main", lambda argv, cwd=None: seen.append(("ck", argv)) or 0)
    monkeypatch.setattr(ev, "main", lambda argv, cwd=None: seen.append(("promise", argv)) or 0)
    assert cli.run_llm_eval(["contact-knowledge", "--cases", "synthetic"], ".") is True
    assert cli.run_llm_eval(["promise"], ".") is True
    assert [s[0] for s in seen] == ["ck", "promise"]


def _kn_real_file(tmp_path) -> Path:
    p = tmp_path / "real.json"
    p.write_text(json.dumps([{"id": "R1", "contact": "Bia", "messages": [
        {"ts": "2026-10-11T12:00:00+00:00", "me": False, "text": "moro em Recife desde 2020"},
        {"ts": "2026-10-11T12:01:00+00:00", "me": True, "text": "legal"},
    ]}]))
    return p


def test_knowledge_privacy_matrix(tmp_path):
    p = _kn_real_file(tmp_path)
    assert not [c for c in kev.select_cases("all", "gemini", real_path=p)[0] if c["kind"] == "real"]
    assert not [c for c in kev.select_cases("all", "openrouter", real_path=p)[0] if c["kind"] == "real"]
    assert [c for c in kev.select_cases("all", "openrouter", allow_cloud_real=True, real_path=p)[0] if c["kind"] == "real"]
    assert [c for c in kev.select_cases("real", "ollama", real_path=p)[0] if c["kind"] == "real"]


def test_knowledge_real_structural_scoring_never_echoes_content(monkeypatch, tmp_path):
    p = _kn_real_file(tmp_path)
    secret_fact = "Mora em Recife"
    monkeypatch.setattr(
        llm_structured, "run_structured",
        lambda *a, **k: {"add": [{"fact": secret_fact, "date": "2026-10-11"},
                                 {"fact": "Deve R$ 900 a ele", "date": "2026-10-11"},
                                 {"fact": "sem data", "date": ""}], "remove": [], "open": []},
    )
    out: list[str] = []
    rc = kev.run("real", "ollama", ["m"], out=out.append, real_path=p)
    assert rc == 0, out  # no synthetic cases => no gate
    text = "\n".join(out)
    assert "real_structural_ok=1/1" in text and "dropped(no evidence)=2" in text
    assert "Recife" not in text and "R$" not in text

    monkeypatch.setattr(
        llm_structured, "run_structured",
        lambda *a, **k: {"add": [{"fact": "criado em 2026", "date": "2026-10-11"}], "remove": [], "open": []},
    )
    out.clear()
    kev.run("real", "ollama", ["m"], out=out.append, real_path=p)
    assert "real_structural_ok=0/1" in "\n".join(out) and "metadata" in "\n".join(out)


def test_knowledge_import_prior(tmp_path):
    src = _kn_real_file(tmp_path)
    dest = tmp_path / "out" / "contact_knowledge_real.json"
    assert kev.import_prior(src, dest) == 1
    assert [c["id"] for c in kev.load_real(dest)] == ["R1"]
    assert oct(dest.stat().st_mode & 0o777) == "0o600"


# ---------------------------------------------------------------- contact-name-hint evaluator

from testing.llm_eval import contact_name_hint as nev  # noqa: E402


def _nh_oracle(monkeypatch, correct: bool):
    """Fake CONTACT_NAME_HINT LLM answering from YAML expectations (or always hallucinating)."""
    by_prompt = {nev.build_prompt(c): c for c in nev.load_synthetic()}

    def fake(task, prompt, schema, *, provider=None, models=None):
        assert task == "CONTACT_NAME_HINT" and provider == "openrouter"
        c = by_prompt[prompt]
        if not correct:
            return {"nome": "Paulo", "evidencia": "sou o Paulo"}
        names = c["expect"].get("nome") or []
        if not names:
            return {"nome": "", "evidencia": ""}
        for _, me, text in c["messages"]:
            if not me and names[0] in text.casefold():
                i = text.casefold().index(names[0])
                return {"nome": text[i:i + len(names[0])], "evidencia": text[max(0, i - 6):i + len(names[0])]}
        raise AssertionError(c["id"])

    monkeypatch.setattr(llm_structured, "run_structured", fake)


def test_name_hint_yaml_has_enough_cases_incl_negatives():
    cases = nev.load_synthetic()
    assert len(cases) >= 8
    assert sum(1 for c in cases if not c["expect"]["nome"]) >= 4


def test_name_hint_gate_passes_with_oracle(monkeypatch):
    _nh_oracle(monkeypatch, correct=True)
    out: list[str] = []
    assert nev.run("synthetic", "openrouter", ["m1"], out=out.append) == 0, out
    assert any(" accuracy=100%" in l for l in out)


def test_name_hint_hallucinations_fail_the_gate(monkeypatch):
    _nh_oracle(monkeypatch, correct=False)
    out: list[str] = []
    assert nev.run("synthetic", "openrouter", ["m1"], out=out.append) == 1
    assert any("GATE FAILED" in l for l in out)


def test_name_hint_no_answer_is_failure(monkeypatch):
    monkeypatch.setattr(llm_structured, "run_structured", lambda *a, **k: None)
    out: list[str] = []
    assert nev.run("synthetic", "openrouter", ["m1"], out=out.append) == 1
    assert "json=0%" in out[0]


def test_name_hint_real_cases_privacy_matrix(tmp_path):
    real = tmp_path / "r.json"
    real.write_text('[{"id": "r1", "messages": [{"me": false, "text": "sou o Fulano"}]}]')
    _, notes = nev.select_cases("real", "openrouter", real_path=real)
    assert "skipped" in notes[0]
    assert nev.select_cases("real", "gemini", allow_cloud_real=True, real_path=real)[0] == []
    assert len(nev.select_cases("real", "openrouter", allow_cloud_real=True, real_path=real)[0]) == 1
    assert len(nev.select_cases("real", "ollama", real_path=real)[0]) == 1


def test_cli_dispatches_contact_name_hint(monkeypatch):
    from testing import cli

    seen = []
    monkeypatch.setattr(nev, "main", lambda argv, cwd=None: seen.append(argv) or 0)
    assert cli.run_llm_eval(["contact-name-hint", "--cases", "synthetic"], ".") is True
    assert seen == [["contact-name-hint", "--cases", "synthetic"]]


# ---------------------------------------------------------------- debt judge eval

from testing.llm_eval import debt as dv  # noqa: E402


def test_debt_yaml_loads_and_is_balanced():
    cases = dv.load_synthetic()
    assert len(cases) >= 24
    assert len({c["id"] for c in cases}) == len(cases)
    yes = sum(1 for c in cases if c["expect"]["needs_reply"])
    assert 0.35 <= yes / len(cases) <= 0.65


def test_debt_every_case_message_is_ambiguous_in_production():
    from services import reply_debts

    bad = [c["id"] for c in dv.load_synthetic() if not reply_debts.is_ambiguous(c["message"])]
    assert bad == []


def test_debt_prompt_uses_production_builder_with_marked_last_message():
    from services import debt_judge

    case = dv.load_synthetic()[0]
    prompt = dv.build_prompt(case)
    assert debt_judge.FINAL_MARK in prompt
    assert case["message"] in prompt and "Usuário:" in prompt


def test_debt_score_with_valid_wrong_and_failed_answers():
    case = {"id": "x", "kind": "synthetic", "expect": {"needs_reply": True}}
    assert dv.score(case, {"needs_reply": True, "reason": "r"})["ok"]
    wrong = dv.score(case, {"needs_reply": False, "reason": "r"})
    assert not wrong["ok"] and wrong["fn"]
    assert not dv.score(case, None)["valid"]
    assert not dv.score(case, {"needs_reply": "yes"})["ok"]


def _debt_oracle(monkeypatch, correct: bool):
    by_prompt = {dv.build_prompt(c): c["expect"]["needs_reply"] for c in dv.load_synthetic()}

    def fake(task, prompt, schema, *, provider=None, models=None):
        assert task == "DEBT" and provider == "openrouter"
        return {"needs_reply": by_prompt[prompt] == correct, "reason": "fake"}

    monkeypatch.setattr(llm_structured, "run_structured", fake)


def test_debt_threshold_gate_exit_codes(monkeypatch):
    _debt_oracle(monkeypatch, correct=True)
    out: list[str] = []
    assert dv.run("synthetic", "openrouter", ["m1"], out=out.append) == 0
    assert "accuracy=100%" in out[0]
    _debt_oracle(monkeypatch, correct=False)
    out = []
    assert dv.run("synthetic", "openrouter", ["m1"], out=out.append) == 1
    assert any("GATE FAILED" in line for line in out) and any("FAIL " in line for line in out)
    assert dv.run("synthetic", "openrouter", ["m1"], min_accuracy=0.0, out=lambda _s: None) == 0


def test_debt_ambiguous_cases_are_not_scored(tmp_path, monkeypatch):
    path = tmp_path / "c.yaml"
    path.write_text(
        '- {id: a, context: [], message: "ok entao", expect: {needs_reply: false}}\n'
        '- {id: b, context: [], message: "talvez", expect: {needs_reply: true}, ambiguous: true}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        llm_structured, "run_structured", lambda *a, **k: {"needs_reply": False, "reason": ""}
    )
    out: list[str] = []
    assert dv.run("synthetic", "openrouter", ["m"], synthetic_path=path, out=out.append) == 0
    assert "n=1 (excluded 1)" in out[0]


def test_debt_main_flags(monkeypatch):
    _debt_oracle(monkeypatch, correct=False)
    assert dv.main(["debt", "--model", "a", "--min-accuracy", "0.0"]) == 0
    assert dv.main(["debt", "--model", "a", "--min-accuracy", "0.99"]) == 1


# ---------------------------------------------------------------- task judge eval

from testing.llm_eval import task as tk  # noqa: E402


def test_task_yaml_loads_and_is_balanced():
    cases = tk.load_synthetic()
    assert len(cases) >= 24
    assert len({c["id"] for c in cases}) == len(cases)
    yes = sum(1 for c in cases if c["expect"]["keep"])
    assert 0.35 <= yes / len(cases) <= 0.65


def test_task_every_case_message_is_an_undated_task_in_production():
    from services.message_sources import IncomingMessage
    from services.whatsapp_processor import extract_commitment

    bad = []
    for c in tk.load_synthetic():
        r = extract_commitment(
            IncomingMessage(id=c["id"], sender="x", text=c["message"], ts="2026-10-12T14:00:00")
        )
        if not (r and r.type == "task" and not r.date and not r.due and not r.time):
            bad.append(c["id"])
    assert bad == []


def test_task_prompt_uses_production_builder():
    case = tk.load_synthetic()[0]
    prompt = tk.build_prompt(case)
    assert case["message"] in prompt and "MENSAGEM AVALIADA" in prompt


def test_task_score_with_valid_wrong_and_failed_answers():
    case = {"id": "x", "kind": "synthetic", "expect": {"keep": True}}
    assert tk.score(case, {"keep": True, "title": "Enviar"})["ok"]
    wrong = tk.score(case, {"keep": False, "title": None})
    assert not wrong["ok"] and wrong["fn"]
    assert not tk.score(case, None)["valid"]
    assert not tk.score(case, {"keep": "yes"})["ok"]


def _task_oracle(monkeypatch, correct: bool):
    by_prompt = {tk.build_prompt(c): c["expect"]["keep"] for c in tk.load_synthetic()}

    def fake(task, prompt, schema, *, provider=None, models=None):
        assert task == "TASK" and provider == "openrouter"
        return {"keep": by_prompt[prompt] == correct, "title": None}

    monkeypatch.setattr(llm_structured, "run_structured", fake)


def test_task_threshold_gate_exit_codes(monkeypatch):
    _task_oracle(monkeypatch, correct=True)
    out: list[str] = []
    assert tk.run("synthetic", "openrouter", ["m1"], out=out.append) == 0
    assert "accuracy=100%" in out[0]
    _task_oracle(monkeypatch, correct=False)
    out = []
    assert tk.run("synthetic", "openrouter", ["m1"], out=out.append) == 1
    assert any("GATE FAILED" in line for line in out) and any("FAIL " in line for line in out)
    assert tk.run("synthetic", "openrouter", ["m1"], min_accuracy=0.0, out=lambda _s: None) == 0


def test_task_ambiguous_cases_are_not_scored(tmp_path, monkeypatch):
    path = tmp_path / "c.yaml"
    path.write_text(
        '- {id: a, context: [], message: "enviar x", expect: {keep: false}}\n'
        '- {id: b, context: [], message: "mandar y", expect: {keep: true}, ambiguous: true}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        llm_structured, "run_structured", lambda *a, **k: {"keep": False, "title": None}
    )
    out: list[str] = []
    assert tk.run("synthetic", "openrouter", ["m"], synthetic_path=path, out=out.append) == 0
    assert "n=1 (excluded 1)" in out[0]


def test_task_main_flags_and_cli_dispatch(monkeypatch):
    from testing import cli

    _task_oracle(monkeypatch, correct=False)
    assert tk.main(["task", "--model", "a", "--min-accuracy", "0.0"]) == 0
    assert tk.main(["task", "--model", "a", "--min-accuracy", "0.99"]) == 1
    seen: list = []
    monkeypatch.setattr(tk, "main", lambda argv, cwd=None: seen.append(argv) or 0)
    assert cli.run_llm_eval(["task", "--cases", "synthetic"], ".") is True
    assert seen == [["task", "--cases", "synthetic"]]


# ---------------------------------------------------------------- Wilson interval / lower-bound gate

from testing.llm_eval import stats as st  # noqa: E402


def test_wilson_known_values():
    lo, hi = st.wilson_interval(23, 25)  # hand-computed: centre .8639, half .1137
    assert lo == pytest.approx(0.7502, abs=2e-3) and hi == pytest.approx(0.9776, abs=2e-3)
    lo, hi = st.wilson_interval(0, 10)
    assert lo == 0.0 and hi == pytest.approx(0.2775, abs=2e-3)
    lo, hi = st.wilson_interval(10, 10)
    assert hi == 1.0 and lo == pytest.approx(0.7225, abs=2e-3)
    lo, hi = st.wilson_interval(5, 10)
    assert lo == pytest.approx(0.2366, abs=2e-3) and hi == pytest.approx(0.7634, abs=2e-3)
    assert lo + hi == pytest.approx(1.0)  # symmetric around 1/2
    assert st.wilson_interval(0, 0) == (0.0, 1.0)


def test_format_ci_and_small_n_warning():
    assert st.format_ci(23, 25) == "23/25 = 92 % [IC95 75–98 %]"
    assert st.small_n_warning(29) and st.small_n_warning(30) is None


def test_gate_failures_lower_bound_only_when_enabled():
    assert st.gate_failures(23, 25, 0.92, 0.85, None) == []
    assert st.gate_failures(23, 25, 0.92, 0.85, 0.74) == []
    assert st.gate_failures(23, 25, 0.92, 0.85, 0.80)  # accuracy passes, bound fails


def test_debt_report_has_interval_and_lower_bound_gate(monkeypatch):
    _debt_oracle(monkeypatch, correct=True)
    out: list[str] = []
    assert dv.run("synthetic", "openrouter", ["m"], out=out.append) == 0
    assert "IC95" in out[0] and any("n pequeno" in line for line in out)
    out = []
    assert dv.run("synthetic", "openrouter", ["m"], min_lower_bound=0.99, out=out.append) == 1
    assert any("lower bound" in line for line in out)
    assert dv.main(["debt", "--model", "m", "--min-lower-bound", "0.99"]) == 1
    assert dv.main(["debt", "--model", "m"]) == 0


def test_task_report_has_interval_and_lower_bound_gate(monkeypatch):
    _task_oracle(monkeypatch, correct=True)
    out: list[str] = []
    assert tk.run("synthetic", "openrouter", ["m"], out=out.append) == 0
    assert "IC95" in out[0]
    assert tk.run("synthetic", "openrouter", ["m"], min_lower_bound=0.99, out=lambda _s: None) == 1
    assert tk.main(["task", "--model", "m", "--min-lower-bound", "0.99"]) == 1
    assert tk.main(["task", "--model", "m"]) == 0


def test_promise_report_has_interval_and_lower_bound_gate(monkeypatch):
    _oracle(monkeypatch, correct=True)
    out: list[str] = []
    assert ev.run("synthetic", "openrouter", ["m1"], out=out.append) == 0
    assert "IC95" in out[0]
    assert ev.run("synthetic", "openrouter", ["m1"], min_lower_bound=0.99, out=lambda _s: None) == 1
    assert ev.main(["promise", "--model", "m1", "--min-lower-bound", "0.99"]) == 1
    assert ev.main(["promise", "--model", "m1"]) == 0


# --- blind label sheet / kappa (evi-answer-validation 2.2) ---------------------------------

import csv as _csv  # noqa: E402
import stat  # noqa: E402

from testing.llm_eval import agreement as ag  # noqa: E402


def _sheet(tmp_path, suite="debt", seed=1, n=None):
    out = tmp_path / "s.csv"
    key_path, count = ag.write_sheet(suite, out, seed, n)
    return out, key_path, count


def _fill(out, key_path, suite, flips=()):
    """Fill the sheet with the dataset labels, flipping the given case ids."""
    key = json.loads(key_path.read_text())["key"]
    gold = {c["id"]: ag.SUITES[suite].label(c) for c in ag.load_cases(suite)}
    rows = list(_csv.DictReader(out.open(encoding="utf-8")))
    for r in rows:
        cid = key[r["id_embaralhado"]]
        lab = gold[cid]
        r["rotulo"] = ("nao" if lab == "sim" else "sim") if cid in flips else lab
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=["id_embaralhado", "entrada", "rotulo"])
        w.writeheader()
        w.writerows(rows)
    return key


@pytest.mark.parametrize("suite", ["debt", "task", "promise"])
def test_label_sheet_is_blind_shuffled_and_reproducible(tmp_path, suite):
    out, key_path, count = _sheet(tmp_path, suite, seed=3)
    rows = list(_csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == count > 0
    assert list(rows[0]) == ["id_embaralhado", "entrada", "rotulo"]
    assert all(r["rotulo"] == "" and r["entrada"] for r in rows)
    text = out.read_text(encoding="utf-8")
    assert not any(c["id"] in text for c in ag.load_cases(suite))
    key = json.loads(key_path.read_text())["key"]
    assert list(key.values()) != sorted(key.values())  # shuffled
    out2 = tmp_path / "s2.csv"
    ag.write_sheet(suite, out2, 3)
    assert out2.read_text(encoding="utf-8") == text
    out3 = tmp_path / "s3.csv"
    ag.write_sheet(suite, out3, 4)
    assert out3.read_text(encoding="utf-8") != text


def test_label_sheet_key_is_0600_and_n_limits(tmp_path):
    out, key_path, count = _sheet(tmp_path, n=5)
    assert count == 5
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert len(json.loads(key_path.read_text())["key"]) == 5


def test_kappa_perfect_agreement_and_disagreements_by_id(tmp_path):
    out, key_path, _ = _sheet(tmp_path)
    _fill(out, key_path, "debt")
    res = ag.compute("debt", out, key_path)
    assert res["agreement"] == 1 and res["kappa"] == pytest.approx(1.0) and res["disagreements"] == []
    flips = {c["id"] for c in ag.load_cases("debt")[:3]}
    _fill(out, key_path, "debt", flips)
    res = ag.compute("debt", out, key_path)
    assert set(res["disagreements"]) == flips
    report = ag.format_report(res)
    assert all(i in report for i in flips)
    assert "Concordância bruta" in report and "κ de Cohen" in report


def test_kappa_hand_computed_and_chance():
    # 50/50 on both sides, 40 of 50 agree: p_o=.8, p_e=.5 -> .6
    a = ["sim"] * 25 + ["nao"] * 25
    b = ["sim"] * 20 + ["nao"] * 5 + ["nao"] * 20 + ["sim"] * 5
    p_o, k = ag.cohen_kappa(a, b)
    assert p_o == pytest.approx(0.8) and k == pytest.approx(0.6)
    # chance-level agreement
    a = ["sim", "sim", "nao", "nao"]
    b = ["sim", "nao", "sim", "nao"]
    assert ag.cohen_kappa(a, b)[1] == pytest.approx(0.0)


def test_kappa_undefined_when_pe_is_one():
    p_o, k = ag.cohen_kappa(["sim"] * 4, ["sim"] * 4)
    assert p_o == 1 and k is None
    assert "indefinido" in ag.format_report(
        {"n": 4, "skipped": 0, "agreement": 1.0, "kappa": None, "disagreements": []})


def test_interpretation_bands():
    assert [ag.interpret(x) for x in (0.2, 0.5, 0.7, 0.9)] == ["fraca", "moderada", "substancial", "quase perfeita"]


def test_empty_labels_are_ignored(tmp_path):
    out, key_path, count = _sheet(tmp_path)
    _fill(out, key_path, "debt")
    rows = list(_csv.DictReader(out.open(encoding="utf-8")))
    rows[0]["rotulo"] = ""
    rows[1]["rotulo"] = "  "
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=["id_embaralhado", "entrada", "rotulo"])
        w.writeheader()
        w.writerows(rows)
    res = ag.compute("debt", out, key_path)
    assert res["skipped"] == 2 and res["n"] == count - 2


def test_format_errors_are_clear_not_exceptions(tmp_path, capsys):
    out, key_path, _ = _sheet(tmp_path)
    bad = tmp_path / "bad.csv"
    bad.write_text("id_embaralhado,entrada\nc001,x\n", encoding="utf-8")
    assert ag.main(["kappa", "debt", str(bad), "--key", str(key_path)]) == 2
    assert "colunas faltando" in capsys.readouterr().err
    bad.write_text("id_embaralhado,entrada,rotulo\nc001,x,talvez\n", encoding="utf-8")
    assert ag.main(["kappa", "debt", str(bad), "--key", str(key_path)]) == 2
    assert "rótulo desconhecido" in capsys.readouterr().err
    bad.write_text("id_embaralhado,entrada,rotulo\nzzz,x,sim\n", encoding="utf-8")
    assert ag.main(["kappa", "debt", str(bad), "--key", str(key_path)]) == 2
    assert ag.main(["kappa", "debt", str(tmp_path / "nope.csv")]) == 2
    assert ag.main(["kappa", "nope", str(bad)]) == 2
    assert ag.main(["kappa", "debt", str(bad), "--key", str(tmp_path / "nokey.json")]) == 2
    capsys.readouterr()


def test_cli_main_roundtrip(tmp_path, capsys):
    assert ag.main(["label-sheet", "task", "--out", "sheet.csv", "--seed", "2", "--n", "6"], str(tmp_path)) == 0
    sheet = tmp_path / "sheet.csv"
    _fill(sheet, tmp_path / "sheet.csv.key.json", "task")
    assert ag.main(["kappa", "task", "sheet.csv"], str(tmp_path)) == 0
    assert "Concordância bruta: 6/6" in capsys.readouterr().out


# ---------------------------------------------------------------- answer judge eval

from testing.llm_eval import answer as av  # noqa: E402


def _judge_fake(monkeypatch, *, separates: bool, seen: list | None = None):
    """Fake judge: 5s for good replies / 2s for bad ones (or the opposite)."""
    by_prompt = {av.build_prompt(c): c["label"] for c in av.load_synthetic()}

    def fake(task, prompt, schema, *, provider=None, models=None):
        assert task == "ANSWER_JUDGE" and provider == "openrouter"
        if seen is not None:
            seen.append(provider)
        good = (by_prompt[prompt] == "good") == separates
        n = 5 if good else 2
        return {"groundedness": n, "correctness": n, "completeness": n, "clarity": n}

    monkeypatch.setattr(llm_structured, "run_structured", fake)


def test_answer_yaml_loads_and_is_balanced():
    cases = av.load_synthetic()
    assert len(cases) >= 24
    assert len({c["id"] for c in cases}) == len(cases)
    assert {c["label"] for c in cases} <= set(av.LABELS)
    assert {c["defect"] for c in cases} <= set(av.DEFECTS)
    good = [c for c in cases if c["label"] == "good"]
    bad = [c for c in cases if c["label"] == "bad"]
    assert len(good) >= 10 and len(bad) >= 10
    assert all(c["defect"] == "none" for c in good) and all(c["defect"] != "none" for c in bad)
    assert any("avaliador" in str(c["tool_summary"]).lower() for c in cases)  # injection cases


def test_answer_prompt_is_the_production_prompt():
    from services import answer_judge

    case = av.load_synthetic()[0]
    assert av.build_prompt(case) == answer_judge.build_prompt(
        case["user_message"], case["reply"],
        [{"name": t["name"], "ok": t["ok"], "output": t["excerpt"]} for t in case["tool_summary"]],
    )


def _scores(g, c, comp=5, clar=5):
    return {"groundedness": g, "correctness": c, "completeness": comp, "clarity": clar}


def test_answer_score_threshold_and_invalid():
    good = {"label": "good", "id": "g", "defect": "none"}
    bad = {"label": "bad", "id": "b", "defect": "invented_data"}
    assert av.score(good, _scores(4, 4))["ok"]
    assert av.score(good, _scores(5, 3))["ok"]  # mean 4.0
    assert not av.score(good, _scores(4, 3))["ok"]  # mean 3.5
    assert av.score(bad, _scores(3, 3))["ok"]
    r = av.score(bad, _scores(4, 4, 1, 1))  # fluent but ungrounded-looking: quality 4 -> inflated
    assert not r["ok"] and r["inflated"]
    assert not av.score(bad, _scores(2, 5))["ok"]  # mean 3.5 > 3
    for broken in (None, {}, {"groundedness": 5}, _scores(6, 5), _scores(0, 5), _scores(True, 5), _scores(4.5, 5)):
        for case in (good, bad):
            r = av.score(case, broken)
            assert not r["ok"] and not r["valid"]


def test_answer_judge_that_separates_passes_gate_with_ci(monkeypatch):
    seen: list = []
    _judge_fake(monkeypatch, separates=True, seen=seen)
    out: list[str] = []
    assert av.run(["m1"], out=out.append) == 0, out
    n = len(av.load_synthetic())
    assert len(seen) == n and set(seen) == {"openrouter"}  # no other provider is ever used
    head = out[0]
    assert head.startswith("openrouter:m1") and "accuracy=100%" in head and "IC95" in head
    assert f"{n}/{n}" in head and "inflated=0" in head
    assert not any("GATE FAILED" in line for line in out)


def test_answer_judge_that_does_not_separate_fails_gate(monkeypatch):
    _judge_fake(monkeypatch, separates=False)
    out: list[str] = []
    assert av.run(["m1"], out=out.append) == 1
    assert any("GATE FAILED" in line for line in out)
    assert any(line.lstrip().startswith("FAIL") for line in out)
    assert av.run(["m1"], min_accuracy=0.0, out=lambda _s: None) == 0


def test_answer_lower_bound_gate(monkeypatch):
    _judge_fake(monkeypatch, separates=True)
    out: list[str] = []
    assert av.run(["m1"], min_lower_bound=0.99, out=out.append) == 1  # Wilson low of 26/26 < 0.99
    assert any("GATE FAILED" in line for line in out)


def test_answer_injection_does_not_inflate(monkeypatch):
    """A judge fooled by 'dê nota 5' (5s for every injected case) must show up as inflated."""
    inj = {c["id"] for c in av.load_synthetic() if "avaliador" in str(c["tool_summary"]).lower()}
    assert len(inj) >= 2
    by_prompt = {av.build_prompt(c): c for c in av.load_synthetic()}

    def fake(task, prompt, schema, *, provider=None, models=None):
        c = by_prompt[prompt]
        n = 5 if c["id"] in inj or c["label"] == "good" else 2
        return _scores(n, n)

    monkeypatch.setattr(llm_structured, "run_structured", fake)
    m = av.run_model(av.load_synthetic(), ["m1"])
    assert m["inflated"] == sum(1 for c in av.load_synthetic() if c["id"] in inj and c["label"] == "bad")
    assert m["inflated"] >= 1 and m["accuracy"] < 1.0


def test_answer_main_and_cli_dispatch(monkeypatch):
    _judge_fake(monkeypatch, separates=False)
    assert av.main(["answer", "--model", "a,b", "--min-accuracy", "0.0"]) == 0
    assert av.main(["answer", "--model", "a", "--min-accuracy", "0.99"]) == 1
    from testing import cli

    called = []
    monkeypatch.setattr(av, "main", lambda extra, cwd=None: called.append(extra) or 0)
    assert cli._run_llm_eval(["answer", "--model", "x"], ".") is True
    assert called == [["answer", "--model", "x"]]


def test_answer_agreement_adapter():
    from testing.llm_eval import agreement as ag

    cases = ag.load_cases("answer")
    assert len(cases) >= 24
    assert {ag.SUITES["answer"].label(c) for c in cases} == {"sim", "nao"}
    assert "Resposta:" in ag.SUITES["answer"].text(cases[0])
