"""Ask your data: type a question in English, get SQL, a chart and an answer."""

import html
import os
import re
import tempfile
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

import engine
import evaluation
from data import build_database

st.set_page_config(page_title="Ask your data", page_icon="📊", layout="wide")


def _cfg(name, default=""):
    value = os.environ.get(name)
    if value:
        return value
    try:
        return str(st.secrets.get(name, default) or default)
    except Exception:
        return default


SETTINGS = engine.Settings(
    api_key=_cfg("LLM_API_KEY"),
    model=_cfg("LLM_MODEL", "openai/gpt-oss-20b"),
    base_url=_cfg("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
)
MAX_QUESTIONS = int(_cfg("MAX_QUESTIONS_PER_SESSION", "25") or 25)

EXAMPLES = [
    ("Revenue by region, 2025", "Show revenue by region for 2025."),
    ("Monthly revenue by channel", "Show monthly revenue by sales channel for 2025."),
    ("Most profitable products", "Which 5 products made the most profit in 2025, and what was their margin?"),
    ("Return rate by city", "What is the return rate by store city? Show every city."),
]

INK, MUTED, RULE = "#18233A", "#5B6577", "#D8DEE8"
FONT = "Public Sans, Helvetica, Arial, sans-serif"
SERIES = ["#18233A", "#2F7D8C", "#A15C07", "#7A869A"]

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Public+Sans:ital,wght@0,400;0,500;0,700;0,800;1,400&display=swap');
:root { --ink:#18233A; --muted:#5B6577; --rule:#D8DEE8; --paper:#FFFFFF; --wash:#F3F5F8;
        --pass:#1F7A4D; --review:#A15C07; --fail:#B42318; }
html, body, [class*="css"], .stApp, .stMarkdown, button, input, textarea, select {
    font-family: 'Public Sans', system-ui, sans-serif !important; }
.stApp { background: var(--paper); color: var(--ink); }
.block-container { max-width: 1080px; padding-top: 2.5rem; padding-bottom: 4rem; }
section[data-testid="stSidebar"] { background: var(--wash); border-right: 1px solid var(--rule); }
section[data-testid="stSidebar"] h3 { font-size: 0.95rem; font-weight: 700; color: var(--ink); margin: 1.4rem 0 0.4rem; }
section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] li { color: var(--ink) !important; font-size: 0.9rem; }
.stButton > button, .stFormSubmitButton > button { border-radius: 4px; border: 1px solid var(--ink);
    background: var(--paper); color: var(--ink); font-weight: 500; box-shadow: none; }
.stButton > button:hover, .stFormSubmitButton > button:hover { background: var(--wash); color: var(--ink); border-color: var(--ink); }
.stFormSubmitButton > button[kind="primaryFormSubmit"], .stFormSubmitButton > button[kind="primary"] {
    background: var(--ink); color: var(--paper); }
.stFormSubmitButton > button[kind="primaryFormSubmit"]:hover { background: #26365A; color: var(--paper); }
.stFormSubmitButton > button p { color: inherit !important; }
button:focus-visible { outline: 2px solid var(--ink) !important; outline-offset: 2px; }
div[data-testid="stForm"] { border: none; padding: 0; }
div[data-testid="InputInstructions"] { display: none; }
.stTextInput input { border-radius: 4px; border-color: var(--ink); font-size: 1.05rem; padding: 0.7rem 0.8rem; }

.app-title { font-size: 2.75rem; font-weight: 800; letter-spacing: -0.02em; line-height: 1.1; margin: 0 0 0.6rem; color: var(--ink); }
.app-lede { font-size: 1.1rem; line-height: 1.55; color: var(--muted); max-width: 62ch; margin: 0 0 0.5rem; }
.app-model { font-size: 0.85rem; color: var(--muted); margin: 0 0 2rem; }
.app-model strong { color: var(--ink); font-weight: 500; }
.examples-label { font-size: 0.9rem; color: var(--muted); margin: 0 0 0.4rem; }

.answer-label { font-size: 0.9rem; color: var(--muted); margin: 2.25rem 0 0.3rem; }
.answer-text { font-size: 1.45rem; line-height: 1.45; font-weight: 500; color: var(--ink); max-width: 46ch; letter-spacing: -0.005em; }
.answer-text strong { font-weight: 800; }
.facts { display: flex; flex-wrap: wrap; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule); margin: 1.5rem 0 1.5rem; }
.fact { padding: 0.75rem 1.5rem 0.75rem 0; margin-right: 1.5rem; border-right: 1px solid var(--rule); font-size: 0.95rem; color: var(--muted); }
.fact:last-child { border-right: none; }
.fact strong { color: var(--ink); font-weight: 700; font-variant-numeric: tabular-nums; }
.fact strong.fixed { color: var(--review); }
.notice { border-left: 3px solid var(--review); padding: 0.6rem 0 0.6rem 1rem; margin: 2rem 0 1rem; font-size: 1.05rem; color: var(--ink); max-width: 70ch; }
.notice.fail { border-left-color: var(--fail); }

.steps { list-style: none; margin: 0.5rem 0 0; padding: 0; counter-reset: step; }
.steps li.step { position: relative; list-style: none; padding: 0 0 1.4rem 2.4rem !important; border-left: 1px solid var(--rule); margin: 0 0 0 0.8rem !important; }
.steps li.step:last-child { border-left-color: transparent; }
.steps li.step::before { counter-increment: step; content: counter(step); position: absolute; left: -0.8rem; top: 0; width: 1.6rem; height: 1.6rem; border-radius: 50%;
    background: var(--paper); border: 1px solid var(--ink); color: var(--ink); font-size: 0.8rem; font-weight: 700; display: flex; align-items: center; justify-content: center; }
.step-head { display: flex; justify-content: space-between; gap: 1rem; align-items: baseline; }
.step-title { font-weight: 700; font-size: 1rem; color: var(--ink); }
.step-meta { font-size: 0.85rem; color: var(--muted); white-space: nowrap; font-variant-numeric: tabular-nums; }
.step-meta .tag { font-weight: 700; margin-right: 0.75rem; }
.tag.done { color: var(--pass); } .tag.fixed { color: var(--review); } .tag.failed, .tag.blocked { color: var(--fail); }
.step-text { font-size: 0.98rem; line-height: 1.55; color: var(--ink); max-width: 72ch; margin-top: 0.2rem; }
.step pre { background: var(--wash); padding: 0.75rem; font-size: 0.82rem; white-space: pre-wrap; margin-top: 0.5rem; color: var(--ink); }

.section-title { font-size: 1.5rem; font-weight: 800; letter-spacing: -0.01em; color: var(--ink); margin: 3.5rem 0 0.4rem; padding-top: 1.75rem; border-top: 1px solid var(--rule); }
.section-lede { font-size: 1rem; line-height: 1.55; color: var(--muted); max-width: 66ch; margin: 0 0 1rem; }
.score { font-size: 3rem; font-weight: 800; letter-spacing: -0.02em; line-height: 1; color: var(--ink); margin: 1.25rem 0 0.3rem; font-variant-numeric: tabular-nums; }
.score-note { font-size: 0.95rem; color: var(--muted); margin: 0 0 1rem; }
.empty { margin-top: 2rem; color: var(--muted); max-width: 62ch; line-height: 1.55; }
.def { margin: 0 0 0.5rem; font-size: 0.88rem; line-height: 1.45; }
.def b { display: block; }
@media (max-width: 760px) { .app-title { font-size: 2.1rem; } .answer-text { font-size: 1.2rem; } .fact { border-right: none; } }
</style>
"""


@st.cache_resource(show_spinner="Building the sample database...")
def get_db():
    path = build_database(Path(tempfile.mkdtemp()) / "sample.db")
    conn = engine.open_readonly(path)
    return conn, engine.schema_text(conn)


def format_answer(text: str) -> str:
    out = html.escape(text or "").replace("\n", "<br>")
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    return re.sub(r"(?<![\w*])\*(?=\S)([^*<]+?)(?<=\S)\*(?![\w*])", r"<em>\1</em>", out)


def pretty_sql(sql: str) -> str:
    """Put each clause on its own line when the model wrote the query on one line."""
    if "\n" in sql.strip():
        return sql.strip()
    clauses = r"(?:LEFT |INNER |CROSS )?JOIN|FROM|WHERE|GROUP BY|HAVING|ORDER BY|LIMIT|UNION(?: ALL)?"
    return re.sub(rf"\s+({clauses})\b", r"\n\1", sql.strip(), flags=re.I)


def _seconds(s: float) -> str:
    return "under 0.01 s" if s < 0.01 else f"{s:.2f} s"


# ---------------------------------------------------------------- chart

def _is_time(series: pd.Series) -> bool:
    name = series.name.lower()
    vals = series.astype(str)
    return (any(k in name for k in ("month", "date", "year", "week", "quarter"))
            or vals.str.fullmatch(r"\d{4}(-\d{2}){0,2}").all())


def make_chart(df: pd.DataFrame):
    """Pick a simple chart for the result, or return None when a table is clearer."""
    if df.empty or len(df) < 2 or len(df) > 60:
        return None
    num = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not c.lower().endswith("id")]
    cat = [c for c in df.columns if c not in num]
    if not num or not cat:
        return None
    y = num[0]
    time_cols = [c for c in cat if _is_time(df[c])]
    other = [c for c in cat if c not in time_cols]
    base = alt.Chart(df).properties(height=320)
    axis = alt.Axis(labelColor=MUTED, titleColor=MUTED, gridColor=RULE, domainColor=RULE, tickColor=RULE,
                    labelFont=FONT, titleFont=FONT, labelFontSize=12, titleFontSize=12)
    yenc = alt.Y(f"{y}:Q", title=y.replace("_", " "), axis=axis)
    if time_cols and df[time_cols[0]].nunique() > 3:
        x = alt.X(f"{time_cols[0]}:O", title=None,
                  axis=alt.Axis(labelAngle=0, labelOverlap=True, labelColor=MUTED, domainColor=RULE, tickColor=RULE,
                                labelFont=FONT, labelFontSize=12))
        if other:
            color = alt.Color(f"{other[0]}:N", scale=alt.Scale(range=SERIES), legend=alt.Legend(orient="top", title=None, labelFont=FONT, labelColor=MUTED))
            chart = base.mark_line(point=True, strokeWidth=2).encode(x=x, y=yenc, color=color,
                                                                       tooltip=list(df.columns))
        else:
            chart = base.mark_line(point=True, strokeWidth=2, color=INK).encode(x=x, y=yenc, tooltip=list(df.columns))
    else:
        label = (other or time_cols)[0]
        group = [c for c in cat if c != label]
        if df[label].nunique() > 25:
            return None
        xenc = alt.X(f"{y}:Q", title=y.replace("_", " "), axis=axis, scale=alt.Scale(nice=True, zero=True))
        yband = alt.Y(f"{label}:N", sort="-x" if not group else None, title=None, axis=axis)
        if group:
            chart = base.mark_bar().encode(
                x=xenc, y=yband, yOffset=f"{group[0]}:N",
                color=alt.Color(f"{group[0]}:N", scale=alt.Scale(range=SERIES), legend=alt.Legend(orient="top", title=None, labelFont=FONT, labelColor=MUTED)),
                tooltip=list(df.columns))
        else:
            chart = base.mark_bar(color=INK).encode(x=xenc, y=yband, tooltip=list(df.columns))
    return (chart.properties(autosize=alt.AutoSizeParams(type="fit", contains="padding"))
            .configure_view(strokeWidth=0).configure(background="#FFFFFF"))


# ---------------------------------------------------------------- page

st.markdown(CSS, unsafe_allow_html=True)
conn, schema = get_db()

with st.sidebar:
    st.markdown("### The data")
    st.markdown("Two years of orders (2024 and 2025) for a fictional home-goods retailer with 12 stores in India. "
                "Generated from a fixed seed, so every answer can be checked.")
    conn.set_authorizer(None)
    try:
        for t in ("orders", "order_items", "products", "customers", "stores", "regions"):
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
            st.markdown(f"**{t}** · {n:,} rows  \n{', '.join(cols)}")
    finally:
        conn.set_authorizer(engine._reader_authorizer)
    st.markdown("### Business definitions")
    st.markdown("The model is given these, so every answer uses the same rules.")
    st.markdown("".join(f'<p class="def"><b>{html.escape(n)}</b>{html.escape(r)}</p>' for n, r in engine.METRICS),
                unsafe_allow_html=True)
    st.markdown("### Safety")
    st.markdown("The database is opened read-only, and SQLite refuses anything except reads. "
                f"Queries stop after {engine.QUERY_TIMEOUT_S:.0f} seconds and return at most {engine.MAX_ROWS} rows.")

st.markdown('<h1 class="app-title">Ask your data</h1>', unsafe_allow_html=True)
st.markdown('<p class="app-lede">Ask a question about two years of sales at a fictional retailer. '
            'A model writes the SQL, the database runs it read-only, and you get the answer, a chart and the query. '
            'If the SQL fails, the model sees the error and fixes it.</p>', unsafe_allow_html=True)
st.markdown(f'<p class="app-model">Running on <strong>{html.escape(SETTINGS.model)}</strong></p>', unsafe_allow_html=True)

if not SETTINGS.api_key and "api.groq.com" in SETTINGS.base_url:
    st.error("LLM_API_KEY is not set. Add it as a secret to use the hosted model.")
    st.stop()

st.session_state.setdefault("count", 0)
st.session_state.setdefault("question", "")

st.markdown('<p class="examples-label">Try an example, or ask your own question</p>', unsafe_allow_html=True)
cols = st.columns(len(EXAMPLES))
for col, (label, q) in zip(cols, EXAMPLES):
    if col.button(label, use_container_width=True):
        st.session_state.question = q
        st.session_state.run = True

with st.form("ask", clear_on_submit=False):
    question = st.text_input("Question", key="question", label_visibility="collapsed",
                             placeholder="For example: which category had the best margin in 2024?")
    submitted = st.form_submit_button("Ask", type="primary")

run = submitted or st.session_state.pop("run", False)
if run and question.strip():
    if st.session_state.count >= MAX_QUESTIONS:
        st.markdown(f'<div class="notice fail">This demo allows {MAX_QUESTIONS} questions per visit. '
                    'Reload the page to start again, or run it yourself from the GitHub repo.</div>', unsafe_allow_html=True)
        st.stop()
    st.session_state.count += 1
    with st.spinner("Writing and running the SQL..."):
        st.session_state.result = engine.ask(question.strip(), conn, schema, SETTINGS)



def render_result(res):

    if res.cannot_answer:
        st.markdown(f'<div class="notice">The data can\'t answer this question: {html.escape(res.cannot_answer)}. '
                    'The sidebar lists what the tables contain.</div>', unsafe_allow_html=True)
    elif res.error:
        st.markdown(f'<div class="notice fail">{html.escape(res.error)}</div>', unsafe_allow_html=True)
    else:
        st.markdown('<p class="answer-label">Answer</p>', unsafe_allow_html=True)
        st.markdown(f'<div class="answer-text">{format_answer(res.answer) or "The query ran, but the model did not write a summary. The rows are below."}</div>',
                    unsafe_allow_html=True)
        fixes = f'<strong class="fixed">{res.repairs}</strong>' if res.repairs else "<strong>0</strong>"
        fix_word = "SQL fix" if res.repairs == 1 else "SQL fixes"
        st.markdown(
            f'<div class="facts"><div class="fact"><strong>{len(res.rows)}{"+" if res.truncated else ""}</strong> rows returned</div>'
            f'<div class="fact">{fixes} {fix_word}</div>'
            f'<div class="fact">Total time <strong>{res.seconds:.2f} s</strong></div></div>', unsafe_allow_html=True)

    df = pd.DataFrame(res.rows, columns=res.columns) if res.columns else pd.DataFrame()
    chart = None if res.error or df.empty else make_chart(df)
    if chart is not None:
        st.altair_chart(chart, use_container_width=True)

    tabs = st.tabs(["SQL", "Result table", "Steps"])
    with tabs[0]:
        if res.sql:
            st.code(pretty_sql(res.sql), language="sql", wrap_lines=True)
        else:
            st.markdown("No query was run.")
    with tabs[1]:
        if df.empty:
            st.markdown("No rows.")
        else:
            st.dataframe(df, use_container_width=True, hide_index=True)
            st.download_button("Download CSV", df.to_csv(index=False).encode(), "result.csv", "text/csv")
    with tabs[2]:
        labels = {"done": "Done", "fixed": "Fixed", "failed": "Failed", "blocked": "Blocked"}
        items = []
        for s in res.steps:
            code = f"<pre>{html.escape(s.code)}</pre>" if s.code else ""
            items.append(
                f'<li class="step"><div class="step-head"><span class="step-title">{html.escape(s.title)}</span>'
                f'<span class="step-meta"><span class="tag {s.status}">{labels.get(s.status, s.status)}</span>{_seconds(s.seconds)}</span></div>'
                f'<div class="step-text">{html.escape(s.detail)}</div>{code}</li>')
        st.markdown(f'<ol class="steps">{"".join(items)}</ol>', unsafe_allow_html=True)


res = st.session_state.get("result")
if res is None:
    st.markdown('<div class="empty">Pick an example above to see the whole path: the question, the SQL the model wrote, '
                'the result rows, a chart, and a plain-English answer. The sidebar lists the tables and the business definitions the model uses.</div>',
                unsafe_allow_html=True)
else:
    render_result(res)

# ---------------------------------------------------------------- accuracy test

n_eval = len(evaluation.load_questions())
st.markdown('<h2 class="section-title">How accurate is it?</h2>', unsafe_allow_html=True)
st.markdown(f'<p class="section-lede">{n_eval} test questions, each with a hand-written reference query. A question passes '
            'when the model\'s query returns the same result, allowing for rounding and column order. '
            f'Running the test uses {n_eval} of your {MAX_QUESTIONS} questions and takes one to three minutes.</p>', unsafe_allow_html=True)
if st.button(f"Run the {n_eval}-question test"):
    if st.session_state.count + n_eval > MAX_QUESTIONS:
        st.markdown('<div class="notice fail">Not enough questions left in this visit to run the test. Reload the page to start again.</div>',
                    unsafe_allow_html=True)
    else:
        st.session_state.count += n_eval
        bar = st.progress(0.0, text="Running the test questions...")
        done = []

        def tick(row):
            done.append(row)
            bar.progress(len(done) / n_eval, text=f"{len(done)} of {n_eval} done")

        st.session_state.eval = (evaluation.evaluate(conn, schema, SETTINGS, on_result=tick), SETTINGS.model)
        bar.empty()

if st.session_state.get("eval"):
    results, model = st.session_state.eval
    passed = sum(r["passed"] for r in results)
    st.markdown(f'<div class="score">{passed} of {len(results)} correct</div>'
                f'<p class="score-note">With {html.escape(model)}. {sum(r["repairs"] > 0 for r in results)} of these needed at least one SQL fix.</p>', unsafe_allow_html=True)
    st.dataframe(pd.DataFrame([{"Question": r["question"], "Result": "Pass" if r["passed"] else "Fail",
                                "SQL fixes": r["repairs"], "Seconds": r["seconds"], "Note": r["note"]} for r in results]),
                 use_container_width=True, hide_index=True)
    for r in results:
        if not r["passed"] and r["sql"]:
            with st.expander(f"Why it failed: {r['question']}"):
                st.markdown(f"{r['note'][:1].upper() + r['note'][1:]}. The model's query:")
                st.code(pretty_sql(r["sql"]), language="sql", wrap_lines=True)
