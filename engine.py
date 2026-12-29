"""Question -> SQL -> result -> answer, with read-only guards and self-repair.

Works with any OpenAI-compatible chat API: Groq, OpenRouter, or a local
Ollama server at http://localhost:11434/v1.
"""

import csv
import io
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from openai import OpenAI

MAX_REPAIRS = 2
MAX_ROWS = 500
QUERY_TIMEOUT_S = 5.0

NO_TOOLS_NOTE = (
    "You have no tools and cannot browse. Work only from the text in the "
    "user's message."
)

METRICS = [
    ("Revenue", "SUM(oi.quantity * p.unit_price * (1 - oi.discount)) over orders with status 'Delivered'"),
    ("Cost", "SUM(oi.quantity * p.unit_cost) over orders with status 'Delivered'"),
    ("Profit", "Revenue minus Cost"),
    ("Margin %", "Profit / Revenue * 100"),
    ("Orders", "COUNT(DISTINCT o.order_id); say which statuses are included"),
    ("Average order value", "Revenue / number of Delivered orders"),
    ("Return rate %", "Returned orders / (Delivered + Returned orders) * 100; Cancelled orders are left out"),
]

SQL_PROMPT = """You write SQLite queries for a retail sales database.

Database schema:
{schema}

Business definitions (always use these):
{metrics}

Rules:
- Write ONE read-only query (SELECT or WITH ... SELECT). Never modify data.
- Dates are TEXT in YYYY-MM-DD form. Use strftime('%Y', order_date) for years and strftime('%Y-%m', order_date) for months.
- Join through the keys shown in the schema. Give every output column a short readable alias.
- Round money to 0 decimals and percentages to 1 decimal.
- Sort results in a useful order and add LIMIT 50 unless the question asks for every row.
- If the question cannot be answered from these tables, reply with exactly one line:
  CANNOT_ANSWER: <short reason>

Reply with the SQL in a ```sql code block and nothing else.

Question: {question}"""

REPAIR_PROMPT = """The query below failed in SQLite.

Question: {question}

Query:
```sql
{sql}
```

Error: {error}

Write a corrected query that follows the same rules and definitions. Reply with the SQL in a ```sql code block and nothing else."""

ANSWER_PROMPT = """Answer the question in one to three sentences, using only the query result below.
Quote the key numbers. Money is in Indian rupees: write it with the ₹ sign.
If the result is empty, say that no rows matched and suggest what to check.
Do not mention SQL, tables or queries.

Question: {question}

Query result ({n_rows} rows{truncated}):
{table}"""


@dataclass
class Settings:
    api_key: str
    model: str
    base_url: str = "https://api.groq.com/openai/v1"


@dataclass
class Step:
    title: str
    status: str  # "done", "fixed", "failed", "blocked"
    detail: str
    seconds: float
    code: str = ""


@dataclass
class Result:
    question: str
    sql: str = ""
    columns: List[str] = field(default_factory=list)
    rows: List[tuple] = field(default_factory=list)
    truncated: bool = False
    answer: str = ""
    error: str = ""
    cannot_answer: str = ""
    repairs: int = 0
    steps: List[Step] = field(default_factory=list)
    seconds: float = 0.0


class UnsafeSQL(ValueError):
    pass


# ---------------------------------------------------------------- model calls

_clients = {}


def _client(settings: Settings) -> OpenAI:
    key = (settings.base_url, settings.api_key)
    if key not in _clients:
        _clients[key] = OpenAI(api_key=settings.api_key or "none", base_url=settings.base_url, timeout=60)
    return _clients[key]


def chat(settings: Settings, prompt: str, temperature: float = 0.0) -> str:
    messages = [{"role": "system", "content": NO_TOOLS_NOTE},
                {"role": "user", "content": prompt}]
    for attempt in range(2):
        try:
            resp = _client(settings).chat.completions.create(
                model=settings.model, messages=messages, temperature=temperature)
            return (resp.choices[0].message.content or "").strip()
        except Exception as exc:
            # gpt-oss on Groq sometimes tries a built-in tool; one retry usually clears it.
            if attempt == 0 and "called a tool" in str(exc):
                continue
            raise
    return ""


# ---------------------------------------------------------------- database

def open_readonly(path) -> sqlite3.Connection:
    """Open the database read-only, with an authorizer that only allows reads."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    conn.set_authorizer(_reader_authorizer)
    return conn


def schema_text(conn: sqlite3.Connection) -> str:
    """CREATE statements plus the values of short text columns, for the prompt."""
    conn.set_authorizer(None)
    try:
        parts = []
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid")]
        for t in tables:
            ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0]
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            notes = []
            for _, col, ctype, *_ in conn.execute(f"PRAGMA table_info({t})"):
                if ctype.upper() == "TEXT" and not col.endswith("date"):
                    vals = [r[0] for r in conn.execute(
                        f"SELECT DISTINCT {col} FROM {t} ORDER BY 1 LIMIT 21")]
                    if len(vals) <= 20:
                        notes.append(f"-- {col} values: " + ", ".join(repr(v) for v in vals))
                if col.endswith("date"):
                    lo, hi = conn.execute(f"SELECT MIN({col}), MAX({col}) FROM {t}").fetchone()
                    notes.append(f"-- {col} ranges from {lo} to {hi}")
            parts.append(f"{ddl.strip()};\n-- {n} rows\n" + "\n".join(notes))
        return "\n\n".join(parts)
    finally:
        conn.set_authorizer(_reader_authorizer)


def _reader_authorizer(action, *_):
    allowed = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
               getattr(sqlite3, "SQLITE_RECURSIVE", 33))
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


def extract_sql(text: str) -> str:
    m = re.search(r"```(?:sql|sqlite)?\s*(.*?)```", text, re.S | re.I)
    sql = m.group(1) if m else text
    return sql.strip()


def check_sql(sql: str) -> str:
    """Reject anything that is not a single read-only query."""
    body = re.sub(r"--[^\n]*", "", sql)
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S).strip().rstrip(";").strip()
    if not body:
        raise UnsafeSQL("the model returned no SQL.")
    if ";" in body:
        raise UnsafeSQL("only one statement is allowed.")
    first = body.split(None, 1)[0].upper()
    if first not in ("SELECT", "WITH"):
        raise UnsafeSQL(f"only SELECT queries are allowed, not {first}.")
    return body


def run_sql(conn: sqlite3.Connection, sql: str, max_rows: int = MAX_ROWS,
            timeout_s: float = QUERY_TIMEOUT_S):
    deadline = time.monotonic() + timeout_s
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(max_rows + 1)
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc):
            raise sqlite3.OperationalError(f"The query took longer than {timeout_s:.0f} seconds and was stopped.")
        raise
    finally:
        conn.set_progress_handler(None, 0)
    return cols, rows[:max_rows], len(rows) > max_rows


def rows_as_csv(columns, rows, limit=40) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(columns)
    for r in rows[:limit]:
        w.writerow(r)
    return buf.getvalue().strip()


# ---------------------------------------------------------------- pipeline

def ask(question: str, conn: sqlite3.Connection, schema: str, settings: Settings,
        on_step: Optional[Callable[[Step], None]] = None) -> Result:
    res = Result(question=question)
    t_start = time.perf_counter()

    def add(step: Step):
        res.steps.append(step)
        if on_step:
            on_step(step)

    metrics = "\n".join(f"- {name}: {rule}" for name, rule in METRICS)

    # 1. Write the SQL
    t0 = time.perf_counter()
    try:
        raw = chat(settings, SQL_PROMPT.format(schema=schema, metrics=metrics, question=question))
    except Exception as exc:
        res.error = f"The model call failed: {exc}"
        add(Step("Write the SQL", "failed", res.error, time.perf_counter() - t0))
        res.seconds = time.perf_counter() - t_start
        return res
    if raw.strip().upper().startswith("CANNOT_ANSWER"):
        res.cannot_answer = raw.split(":", 1)[-1].strip() or "The data doesn't cover this question."
        add(Step("Write the SQL", "blocked",
                 f"The model said the data can't answer this: {res.cannot_answer}", time.perf_counter() - t0))
        res.seconds = time.perf_counter() - t_start
        return res
    sql = extract_sql(raw)
    add(Step("Write the SQL", "done", "The model turned the question into a query, using the schema and the business definitions.",
             time.perf_counter() - t0, sql))

    # 2-3. Check, run, and repair up to MAX_REPAIRS times
    attempt = 0
    while True:
        t0 = time.perf_counter()
        try:
            sql = check_sql(sql)
            cols, rows, truncated = run_sql(conn, sql)
            label = "Run the query" if attempt == 0 else f"Run the fixed query"
            add(Step(label, "done",
                     f"Read-only check passed. The query returned {len(rows)}{'+' if truncated else ''} rows.",
                     time.perf_counter() - t0))
            res.sql, res.columns, res.rows, res.truncated = sql, cols, rows, truncated
            break
        except UnsafeSQL as exc:
            res.error = f"The query was blocked: {exc}"
            add(Step("Check the query is read-only", "blocked", res.error, time.perf_counter() - t0, sql))
            res.sql = sql
            res.seconds = time.perf_counter() - t_start
            return res
        except sqlite3.Error as exc:
            err = str(exc)
            if "not authorized" in err:
                res.error = "The query was blocked: it tried to do something other than read data."
                add(Step("Check the query is read-only", "blocked", res.error, time.perf_counter() - t0, sql))
                res.sql = sql
                res.seconds = time.perf_counter() - t_start
                return res
            if attempt >= MAX_REPAIRS:
                res.error = f"The query still failed after {MAX_REPAIRS} fixes: {err}"
                add(Step("Run the query", "failed", res.error, time.perf_counter() - t0, sql))
                res.sql = sql
                res.seconds = time.perf_counter() - t_start
                return res
            attempt += 1
            res.repairs = attempt
            try:
                fixed = extract_sql(chat(settings, REPAIR_PROMPT.format(question=question, sql=sql, error=err)))
            except Exception as call_exc:
                res.error = f"The model call failed: {call_exc}"
                add(Step("Fix the query", "failed", res.error, time.perf_counter() - t0))
                res.seconds = time.perf_counter() - t_start
                return res
            add(Step("Fix the query", "fixed",
                     f"SQLite returned an error, so the model was shown it and rewrote the query (fix {attempt} of {MAX_REPAIRS}). Error: {err}",
                     time.perf_counter() - t0, fixed))
            sql = fixed

    # 4. Write the answer
    t0 = time.perf_counter()
    try:
        res.answer = chat(settings, ANSWER_PROMPT.format(
            question=question, n_rows=len(res.rows),
            truncated=", first rows only" if res.truncated or len(res.rows) > 40 else "",
            table=rows_as_csv(res.columns, res.rows) if res.rows else "(no rows)"), temperature=0.2)
        add(Step("Write the answer", "done", "The model summarised the result rows in plain English.",
                 time.perf_counter() - t0))
    except Exception as exc:
        res.answer = ""
        add(Step("Write the answer", "failed", f"The model call failed: {exc}", time.perf_counter() - t0))
    res.seconds = time.perf_counter() - t_start
    return res
