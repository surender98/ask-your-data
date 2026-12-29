"""Measure how often the model's SQL returns the same result as a reference query.

Usage:
    LLM_API_KEY=... python eval/run_eval.py
    LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=llama3.2 python eval/run_eval.py

Scoring rules are in evaluation.py. Results are written to eval/results.md.
"""

import argparse
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import engine  # noqa: E402
import evaluation  # noqa: E402
from data import build_database  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--questions", default=str(evaluation.QUESTIONS_PATH))
    ap.add_argument("--out", default=str(ROOT / "eval" / "results.md"))
    args = ap.parse_args()

    settings = engine.Settings(
        api_key=os.environ.get("LLM_API_KEY", ""),
        model=os.environ.get("LLM_MODEL", "openai/gpt-oss-20b"),
        base_url=os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
    )
    conn = engine.open_readonly(build_database(Path(tempfile.mkdtemp()) / "sample.db"))
    schema = engine.schema_text(conn)

    def show(r):
        print(f"{r['id']}  {'PASS' if r['passed'] else 'FAIL'}  fixes={r['repairs']}  {r['question']}  {r['note']}")

    results = evaluation.evaluate(conn, schema, settings, evaluation.load_questions(args.questions), show)
    line = evaluation.summary(results, settings.model)
    lines = ["# Evaluation results", "", f"Run on {date.today().isoformat()}. {line}", "",
             "| ID | Question | Result | SQL fixes | Seconds | Note |", "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {r['id']} | {r['question']} | {'pass' if r['passed'] else 'fail'} | {r['repairs']} | {r['seconds']} | "
              f"{r['note'].replace('|', '/')} |" for r in results]
    Path(args.out).write_text("\n".join(lines) + "\n")
    print("\n" + line + f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
