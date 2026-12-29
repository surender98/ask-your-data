"""Scores the model against the reference questions in eval/questions.json.

A question passes when every column of the reference result has a matching
column in the model's result (same values, in any order unless the question
asks for a ranking), and both results have the same number of rows. Extra
columns are allowed. Numbers match within 0.5% or 1 unit, so rounding
differences don't count as errors.
"""

import json
import time
from pathlib import Path

import engine

QUESTIONS_PATH = Path(__file__).resolve().parent / "eval" / "questions.json"


def load_questions(path=QUESTIONS_PATH):
    return json.loads(Path(path).read_text())


def _close(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(1.0, 0.005 * max(abs(a), abs(b)))
    return str(a).strip().lower() == str(b).strip().lower()


def _column_matches(ref_col, got_col, ordered):
    if len(ref_col) != len(got_col):
        return False
    if ordered:
        return all(_close(a, b) for a, b in zip(ref_col, got_col))
    remaining = list(got_col)
    for a in ref_col:
        for i, b in enumerate(remaining):
            if _close(a, b):
                del remaining[i]
                break
        else:
            return False
    return True


def results_match(ref_rows, got_rows, ordered=False):
    if len(ref_rows) != len(got_rows):
        return False
    if not ref_rows:
        return True
    ref_cols = list(zip(*ref_rows))
    got_cols = list(zip(*got_rows))
    used = set()
    for rc in ref_cols:
        for j, gc in enumerate(got_cols):
            if j not in used and _column_matches(rc, gc, ordered):
                used.add(j)
                break
        else:
            return False
    return True


def why_different(ref_rows, got_rows):
    """A short reason a result didn't match, for the results table."""
    if len(ref_rows) != len(got_rows):
        return f"returned {len(got_rows)} rows, expected {len(ref_rows)}"
    if not results_match(ref_rows, got_rows, ordered=False):
        return "values differ from the reference"
    return "right values, wrong order"


def evaluate(conn, schema, settings, questions=None, on_result=None):
    """Run every reference question through the pipeline and score it."""
    questions = questions or load_questions()
    results = []
    for q in questions:
        _, ref_rows, _ = engine.run_sql(conn, q["sql"])
        t0 = time.perf_counter()
        res = engine.ask(q["question"], conn, schema, settings)
        ok = (not res.error and not res.cannot_answer
              and results_match(ref_rows, res.rows, q.get("ordered", False)))
        note = res.error or (f"cannot answer: {res.cannot_answer}" if res.cannot_answer else "")
        if not ok and not note:
            note = why_different(ref_rows, res.rows)
        row = {"id": q["id"], "question": q["question"], "passed": ok, "repairs": res.repairs,
               "seconds": round(time.perf_counter() - t0, 1), "note": note, "sql": res.sql}
        results.append(row)
        if on_result:
            on_result(row)
    return results


def summary(results, model):
    passed = sum(r["passed"] for r in results)
    fixed = sum(r["repairs"] > 0 for r in results)
    total = len(results)
    return (f"{passed} of {total} correct ({100 * passed / total:.0f}%) with {model}. "
            f"{fixed} needed at least one SQL fix.")
