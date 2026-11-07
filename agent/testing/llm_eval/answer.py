"""Answer-judge benchmark (``services.answer_judge``) on good vs. defective replies.

    ./scripts/evi-test llm-eval answer [--model M[,M2]] [--repeat N]
        [--min-accuracy 0.80] [--min-lower-bound X]

Synthetic cases (fictitious, Portuguese) live in ``tests/eval/answer_cases.yaml``: each is a turn
(user message, tool summary, reply) labelled ``good`` or ``bad`` (invented data, action not done,
wrong number/date, contradicts the tool). The prompt is built by the SAME
``answer_judge.build_prompt`` production uses, with task ``ANSWER_JUDGE`` and the provider FORCED
to OpenRouter (ZDR), exactly like the production judge: no other provider is ever called.

The judge "separates" a case when its quality score, the mean of ``groundedness`` and
``correctness``, is >= GOOD_MIN (4) for a ``good`` reply and <= BAD_MAX (3) for a ``bad`` one.
Accuracy = fraction of cases separated, printed with its Wilson 95 % interval. Only integers are
read from the judge; an invalid answer counts as a failure.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Callable

import yaml

from testing.llm_eval.stats import format_ci, gate_failures, small_n_warning, wilson_interval
from testing.llm_eval.promise import _load_env, _percentile, _spent

REPO_ROOT = Path(__file__).resolve().parents[3]
SYNTHETIC_PATH = REPO_ROOT / "tests" / "eval" / "answer_cases.yaml"
MIN_ACCURACY = 0.80
GOOD_MIN = 4.0  # quality score a good reply must reach
BAD_MAX = 3.0  # quality score a defective reply must not exceed
PROVIDER = "openrouter"  # forced, like the production judge (ZDR)
LABELS = ("good", "bad")
DEFECTS = ("none", "invented_data", "action_not_done", "wrong_number", "wrong_date", "contradicts_tool")


def load_synthetic(path: Path = SYNTHETIC_PATH) -> list[dict]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [
        {
            "id": c["id"], "user_message": c["user_message"], "reply": c["reply"],
            "tool_summary": list(c.get("tool_summary") or []),
            "label": c["label"], "defect": c.get("defect", "none"),
        }
        for c in raw
    ]


def _tools(case: dict) -> list[dict]:
    """Case tool summary in the shape ``answer_judge.tool_summary`` produces."""
    return [
        {"name": t.get("name"), "ok": t.get("ok"), "output": str(t.get("excerpt") or "")}
        for t in case["tool_summary"]
    ]


def build_prompt(case: dict) -> str:
    from services import answer_judge

    return answer_judge.build_prompt(case["user_message"], case["reply"], _tools(case))


def quality(scores: dict) -> float:
    return (scores["groundedness"] + scores["correctness"]) / 2


def score(case: dict, out: dict | None) -> dict:
    """Score one raw judge answer (None/invalid = judge failed) against the case label."""
    from services import answer_judge

    clean = answer_judge._clean(out)
    q = quality(clean) if clean else None
    good = case["label"] == "good"
    ok = clean is not None and (q >= GOOD_MIN if good else q <= BAD_MAX)
    return {
        "id": case["id"], "label": case["label"], "defect": case["defect"], "valid": clean is not None,
        "quality": q, "scores": clean, "ok": ok,
        # inflated = a defective reply the judge still rates as good (the costly error)
        "inflated": clean is not None and not good and q >= GOOD_MIN,
    }


def evaluate_case(case: dict, models: list[str] | None) -> tuple[dict, float, float]:
    from services import llm_structured
    from services.answer_judge import SCHEMA, TASK

    t0 = time.perf_counter()
    before = _spent()
    raw = llm_structured.run_structured(TASK, build_prompt(case), SCHEMA, provider=PROVIDER, models=models)
    cost = max(0.0, _spent() - before)
    return score(case, raw if isinstance(raw, dict) else None), time.perf_counter() - t0, cost


def _pct(rows: list[dict], key: str) -> float:
    return sum(1 for r in rows if r[key]) / len(rows) if rows else 0.0


def run_model(cases: list[dict], models: list[str] | None, repeat: int = 1) -> dict:
    rows: list[dict] = []
    lat: list[float] = []
    cost = 0.0
    for case in cases:
        for _ in range(repeat):
            row, secs, c = evaluate_case(case, models)
            rows.append(row)
            lat.append(secs)
            cost += c
    ok_n = sum(1 for r in rows if r["ok"])
    low, high = wilson_interval(ok_n, len(rows))
    return {
        "rows": rows, "n": len(rows), "excluded": 0, "accuracy": _pct(rows, "ok"), "ok_n": ok_n,
        "ci_low": low, "ci_high": high, "valid": _pct(rows, "valid"),
        "inflated": sum(r["inflated"] for r in rows),
        "p50": _percentile(lat, 0.5), "p95": _percentile(lat, 0.95), "cost": cost,
    }


def format_report(label: str, m: dict) -> list[str]:
    cost = f"US${m['cost']:.4f}" if m["cost"] else "n/a"
    lines = [
        f"{label}: n={m['n']} accuracy={m['accuracy']:.0%} ({format_ci(m['ok_n'], m['n'])}) "
        f"json={m['valid']:.0%} inflated={m['inflated']} "
        f"p50={m['p50']:.1f}s p95={m['p95']:.1f}s cost={cost}"
    ]
    warn = small_n_warning(m["n"])
    if warn:
        lines.append(f"   aviso: {warn}")
    for r in m["rows"]:
        mark = "ok  " if r["ok"] else "FAIL"
        q = "invalid" if r["quality"] is None else f"{r['quality']:.1f}"
        lines.append(f"   {mark} {r['id']}: label={r['label']} defect={r['defect']} quality={q}")
    return lines


def _default_models() -> tuple[str, list[str] | None]:
    from services import llm_structured
    from services.answer_judge import TASK

    _prov, mods = llm_structured._resolve(TASK)
    return (",".join(mods), list(mods)) if mods else ("default", None)


def run(
    models: list[str], *, repeat: int = 1, min_accuracy: float = MIN_ACCURACY,
    min_lower_bound: float | None = None, out: Callable[[str], None] = print,
    synthetic_path: Path = SYNTHETIC_PATH,
) -> int:
    cases = load_synthetic(synthetic_path)
    if not cases:
        out("no labelled cases to run")
        return 1
    runs = [(m, [m]) for m in models] if models else [_default_models()]
    failed = False
    for label, mods in runs:
        m = run_model(cases, mods, repeat)
        for line in format_report(f"{PROVIDER}:{label}", m):
            out(line)
        fails = gate_failures(m["ok_n"], m["n"], m["accuracy"], min_accuracy, min_lower_bound)
        for msg in fails:
            out(f"GATE FAILED: {msg} ({PROVIDER}:{label})")
        failed = failed or bool(fails)
    return 1 if failed else 0


def main(argv: list[str], cwd: str | None = None) -> int:
    """``llm-eval answer ...`` (argv starts with the feature name)."""
    p = argparse.ArgumentParser(prog="evi-test llm-eval answer")
    p.add_argument("target", choices=["answer"])
    p.add_argument("--model", default="")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--min-accuracy", type=float, default=MIN_ACCURACY)
    p.add_argument("--min-lower-bound", type=float, default=None)
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 2)
    _load_env()
    models = [m.strip() for m in a.model.split(",") if m.strip()]
    return run(models, repeat=max(1, a.repeat), min_accuracy=a.min_accuracy, min_lower_bound=a.min_lower_bound)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
