"""Blind labelling sheet and Cohen's kappa for the llm-eval datasets (evi-answer-validation).

``label-sheet <suite>`` writes a shuffled CSV with only the input text and an empty ``rotulo``
column (no expected label, no case id), plus a ``<out>.key.json`` (mode 0600) mapping the shuffled
id to the dataset case. ``kappa <suite> <csv>`` compares the human labels with the dataset's.
Each suite has an adapter (dataset path, input text, label); ``answer`` can register its own.
"""

from __future__ import annotations

import csv
import json
import os
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
LABELS = ("sim", "nao")
_ALIASES = {
    "sim": "sim", "s": "sim", "true": "sim", "1": "sim", "yes": "sim",
    "nao": "nao", "não": "nao", "n": "nao", "false": "nao", "0": "nao", "no": "nao",
}
COLUMNS = ("id_embaralhado", "entrada", "rotulo")


class AgreementError(Exception):
    """User-facing input error (bad CSV, unknown label, missing key)."""


def _dialogue(c: dict) -> str:
    lines = [f"[{w}] {t}" for w, t in c.get("context") or []]
    who = c.get("who")
    lines.append(f">> [{who}] {c['message']}" if who else f">> {c['message']}")
    for w, t, *_ in c.get("after") or []:
        lines.append(f"(depois) [{w}] {t}")
    return "\n".join(lines)


@dataclass(frozen=True)
class Suite:
    path: Path
    text: Callable[[dict], str]
    label: Callable[[dict], str | None]
    question: str


def _bool_label(key: str) -> Callable[[dict], str | None]:
    def label(c: dict) -> str | None:
        v = (c.get("expect") or {}).get(key)
        return None if v is None else ("sim" if v else "nao")
    return label


def _answer_text(c: dict) -> str:
    tools = "\n".join(f"- {t.get('name')} ({'ok' if t.get('ok') else 'falhou'}): {t.get('excerpt')}"
                      for t in c.get("tool_summary") or []) or "(nenhuma)"
    return f"Pergunta: {c['user_message']}\nFerramentas:\n{tools}\nResposta: {c['reply']}"


SUITES: dict[str, Suite] = {
    "answer": Suite(REPO_ROOT / "tests/eval/answer_cases.yaml", _answer_text,
                    lambda c: {"good": "sim", "bad": "nao"}.get(c.get("label")),
                    "a resposta está correta e fundamentada nas ferramentas?"),
    "debt": Suite(REPO_ROOT / "tests/eval/debt_cases.yaml", _dialogue, _bool_label("needs_reply"),
                  "a última mensagem do contato espera resposta?"),
    "task": Suite(REPO_ROOT / "tests/eval/task_cases.yaml", _dialogue, _bool_label("keep"),
                  "é algo que o usuário precisa fazer?"),
    "promise": Suite(REPO_ROOT / "tests/eval/promise_cases.yaml",
                     lambda c: f"(contato: {c.get('contact', '?')})\n{_dialogue(c)}", _bool_label("store"),
                     "deve virar promessa pendente?"),
}


def load_cases(suite: str) -> list[dict]:
    """Scored (non-ambiguous, labelled) cases of the suite's synthetic dataset."""
    s = SUITES[suite]
    raw = yaml.safe_load(s.path.read_text(encoding="utf-8")) or []
    return [c for c in raw if not c.get("ambiguous") and s.label(c) is not None]


def write_sheet(suite: str, out: Path, seed: int = 0, n: int | None = None) -> tuple[Path, int]:
    s = SUITES[suite]
    cases = load_cases(suite)
    random.Random(seed).shuffle(cases)
    if n is not None:
        cases = cases[: max(0, n)]
    key: dict[str, str] = {}
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(COLUMNS)
        for i, c in enumerate(cases, 1):
            sid = f"c{i:03d}"
            key[sid] = c["id"]
            w.writerow([sid, s.text(c), ""])
    key_path = Path(str(out) + ".key.json")
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"suite": suite, "seed": seed, "key": key}, fh, ensure_ascii=False, indent=1)
    os.chmod(key_path, 0o600)
    return key_path, len(cases)


def cohen_kappa(a: list[str], b: list[str]) -> tuple[float, float | None]:
    """``(raw agreement, kappa)``; kappa is ``None`` when undefined (p_e == 1)."""
    n = len(a)
    if n == 0 or n != len(b):
        raise ValueError("listas vazias ou de tamanhos diferentes")
    p_o = sum(x == y for x, y in zip(a, b)) / n
    p_e = sum((a.count(c) / n) * (b.count(c) / n) for c in set(a) | set(b))
    if p_e >= 1.0:
        return p_o, None
    return p_o, (p_o - p_e) / (1 - p_e)


def interpret(k: float) -> str:
    if k < 0.4:
        return "fraca"
    if k < 0.6:
        return "moderada"
    if k < 0.8:
        return "substancial"
    return "quase perfeita"


def _read_key(path: Path, suite: str) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        key = data["key"]
        if not isinstance(key, dict):
            raise TypeError
    except OSError:
        raise AgreementError(f"arquivo de chave não encontrado: {path}") from None
    except (ValueError, KeyError, TypeError):
        raise AgreementError(f"arquivo de chave inválido: {path}") from None
    if data.get("suite") not in (None, suite):
        raise AgreementError(f"a chave é da suite '{data.get('suite')}', não '{suite}'")
    return key


def compute(suite: str, sheet: Path, key_path: Path) -> dict:
    key = _read_key(key_path, suite)
    by_id = {c["id"]: c for c in load_cases(suite)}
    try:
        with sheet.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            missing = {"id_embaralhado", "rotulo"} - set(reader.fieldnames or [])
            if missing:
                raise AgreementError(f"colunas faltando no CSV: {', '.join(sorted(missing))}")
            rows = list(reader)
    except OSError:
        raise AgreementError(f"CSV não encontrado: {sheet}") from None
    except (csv.Error, UnicodeDecodeError) as e:
        raise AgreementError(f"CSV inválido: {e}") from None
    human: list[str] = []
    gold: list[str] = []
    ids: list[str] = []
    skipped = 0
    for r in rows:
        sid = (r.get("id_embaralhado") or "").strip()
        raw = (r.get("rotulo") or "").strip().lower()
        if sid not in key:
            raise AgreementError(f"id_embaralhado desconhecido na chave: '{sid}'")
        if not raw:
            skipped += 1
            continue
        if raw not in _ALIASES:
            raise AgreementError(f"rótulo desconhecido '{raw}' em {sid} (use sim/nao)")
        case = by_id.get(key[sid])
        if case is None:
            raise AgreementError(f"caso da chave não existe mais no dataset: {sid}")
        human.append(_ALIASES[raw])
        gold.append(SUITES[suite].label(case))
        ids.append(key[sid])
    if not human:
        raise AgreementError("nenhuma linha rotulada no CSV")
    p_o, kappa = cohen_kappa(human, gold)
    return {
        "n": len(human), "skipped": skipped, "agreement": p_o, "kappa": kappa,
        "disagreements": [i for i, h, g in zip(ids, human, gold) if h != g],
    }


def format_report(res: dict) -> str:
    n, d = res["n"], res["disagreements"]
    lines = [
        f"Linhas comparadas: {n} (ignoradas, sem rótulo: {res['skipped']})",
        f"Concordância bruta: {n - len(d)}/{n} = {round(100 * res['agreement'])} %",
    ]
    k = res["kappa"]
    if k is None:
        lines.append("κ de Cohen: indefinido (só uma categoria presente nos dois lados, p_e = 1)")
    else:
        lines.append(f"κ de Cohen: {k:.2f} ({interpret(k)})")
    lines.append(f"Divergências ({len(d)}): " + (", ".join(d) if d else "nenhuma"))
    return "\n".join(lines)


def _opt(argv: list[str], flag: str) -> str | None:
    if flag in argv:
        i = argv.index(flag)
        if i + 1 >= len(argv):
            raise AgreementError(f"{flag} exige um valor")
        return argv[i + 1]
    return None


def _positionals(argv: list[str]) -> list[str]:
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a.startswith("--"):
            skip = True
        else:
            out.append(a)
    return out


def main(argv: list[str], cwd: str | None = None) -> int:
    """``label-sheet <suite> [--out F] [--seed N] [--n K]`` | ``kappa <suite> <csv> [--key F]``."""
    try:
        cmd, pos = argv[0], _positionals(argv[1:])
        if not pos or pos[0] not in SUITES:
            raise AgreementError(f"uso: {cmd} <{'|'.join(SUITES)}> ...")
        suite = pos[0]
        base = Path(cwd) if cwd else Path.cwd()
        if cmd == "label-sheet":
            out = Path(_opt(argv, "--out") or f"data/eval/{suite}_label_sheet.csv")
            out = out if out.is_absolute() else base / out
            try:
                seed, n = int(_opt(argv, "--seed") or 0), _opt(argv, "--n")
                n = int(n) if n is not None else None
            except ValueError:
                raise AgreementError("--seed e --n devem ser inteiros") from None
            key_path, count = write_sheet(suite, out, seed, n)
            print(f"{count} casos ({SUITES[suite].question}) -> {out}\nchave (não entregue ao anotador): {key_path}")
            print("Preencha a coluna 'rotulo' com sim/nao e rode: llm-eval kappa", suite, out)
            return 0
        if len(pos) < 2:
            raise AgreementError(f"uso: kappa <{'|'.join(SUITES)}> <csv_rotulado> [--key FILE]")
        sheet = Path(pos[1]) if Path(pos[1]).is_absolute() else base / pos[1]
        key = _opt(argv, "--key")
        key_path = (Path(key) if key else Path(str(sheet) + ".key.json"))
        key_path = key_path if key_path.is_absolute() else base / key_path
        print(format_report(compute(suite, sheet, key_path)))
        return 0
    except AgreementError as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2
