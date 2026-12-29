# Ask your data

Type a question about sales in plain English. A language model writes the SQL, the database runs it read-only, and you get a plain-English answer, a chart and the query itself. If the SQL fails, the model is shown the error and fixes it.

**Live demo:** [surender-ask-your-data.streamlit.app](https://surender-ask-your-data.streamlit.app/)

Built by [Surender Kumar](https://www.linkedin.com/in/surender-kumar-data), a data analyst who builds AI apps. It joins the two halves of that work: the SQL and metric definitions an analyst owns, and the LLM pipeline an AI engineer builds around them.

## How a question becomes an answer

```mermaid
flowchart TD
    Q[Question in English] --> W[Model writes SQL from the schema and business definitions]
    W --> C{Read-only check}
    C -->|not a single SELECT| B[Blocked, nothing runs]
    C -->|ok| R[Run on a read-only database, 5 s limit, 500 rows max]
    R -->|SQLite error| F[Model sees the error and rewrites the query, up to 2 times]
    F --> C
    R -->|rows| A[Model writes a short answer from the rows only]
    A --> V[Answer, chart, result table and SQL]
    W -->|data can't answer it| N[Says so instead of guessing]
```

## Design choices

- **Business definitions go into the prompt.** Revenue, profit, margin, average order value and return rate each have one written definition, such as "revenue counts Delivered orders only, after discount". Without them, two phrasings of the same question can return two different revenue numbers. The definitions are listed in the app's sidebar too.
- **Three layers keep it read-only.** A keyword check allows one SELECT or WITH statement. The database file is opened in read-only mode. A SQLite authorizer refuses every action except reads, which also catches a write hidden inside a CTE. Queries stop after 5 seconds and return at most 500 rows.
- **Errors are fed back, not hidden.** When SQLite rejects a query (a wrong column name, a bad join), the model gets the exact error message and one more try, up to two fixes. The app shows each fix in its Steps tab.
- **Answers come from the rows.** The model that writes the summary only sees the query result, so the numbers in the answer match the table below it.
- **It can say no.** Questions the tables can't answer (weather, staff, marketing spend) get a clear "the data can't answer this" instead of an invented query.

## Accuracy

`eval/questions.json` holds 12 test questions, each with a hand-written reference query. They cover joins across five tables, date filters, ratios, rankings and multi-year comparisons. A question passes when the model's query returns the same result as the reference: every reference column must appear with the same values and the same row count. Rounding differences and column order don't count against it, and ranking questions must also match the order.

Run the test from the app ("How accurate is it?") or from the command line:

```bash
LLM_API_KEY=your_key python eval/run_eval.py
```

It writes a table of results to `eval/results.md`.

**Results on the live demo, 29 Dec 2026, with `openai/gpt-oss-20b` on Groq:**

| Run | Correct | SQL fixes needed |
| --- | --- | --- |
| 1 | 11 of 12 | 0 |
| 2 | 12 of 12 | 0 |

The one miss in run 1 was the return-rate question; it passed in run 2 and when asked on its own. The model doesn't always write the same query twice, which is why the test is worth running more than once. On Groq's free tier, later questions in a run take about 13 seconds each instead of about 1, because the API client waits out the rate limit.

## The data

Two years (2024 and 2025) of orders for a fictional home-goods retailer with 12 stores across four regions of India: 9,000 orders, 14,625 order lines, 18 products and 1,200 customers. `data.py` generates it from a fixed seed when the app starts, so every run has the same numbers and the test answers never change. It has a festive-season peak in October and November, online sales growing from 2024 to 2025, and one store with a return-rate problem to find.

| Table | What it holds |
| --- | --- |
| `orders` | Date, customer, store, channel (Store or Online), status (Delivered, Returned, Cancelled) |
| `order_items` | Product, quantity and discount for each order line |
| `products` | Name, category, unit price and unit cost in rupees |
| `customers` | Segment (Consumer, Small Business, Corporate), home store, signup date |
| `stores`, `regions` | 12 cities in North, South, East and West |

## Run it yourself

You need Python 3.10+ and either a free [Groq](https://console.groq.com/) API key or a local [Ollama](https://ollama.com/) model.

```bash
git clone https://github.com/surender98/ask-your-data.git
cd ask-your-data
pip install -r requirements.txt

# Groq (default model: openai/gpt-oss-20b)
LLM_API_KEY=your_key streamlit run app.py

# or Ollama, through its OpenAI-compatible endpoint
LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=llama3.2 LLM_API_KEY=ollama streamlit run app.py
```

| Setting | Default | Purpose |
| --- | --- | --- |
| `LLM_API_KEY` | none | API key for the model endpoint |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` | Any OpenAI-compatible endpoint |
| `LLM_MODEL` | `openai/gpt-oss-20b` | Model name at that endpoint |
| `MAX_QUESTIONS_PER_SESSION` | `25` | Question limit per browser session |

Run the tests with `pip install pytest && pytest -q`. They check the read-only guards, the timeout and row limit, the repair loop and the scoring rules, without calling a model.

**Free hosting on Streamlit Community Cloud.** Create an app from this repo with main file `app.py`, and add `LLM_API_KEY = "your_key"` under Advanced settings > Secrets.

## Files

| File | What it does |
| --- | --- |
| `app.py` | Streamlit interface: examples, answer, chart, SQL, steps and the accuracy test |
| `engine.py` | Prompts, read-only checks, query runner, repair loop and answer step |
| `data.py` | Generates the sample database |
| `evaluation.py` | Scores model queries against the reference queries |
| `eval/questions.json` | The 12 test questions and reference SQL |
| `eval/run_eval.py` | Command-line test run |
| `tests/test_engine.py` | Tests for the guards, repair loop and scoring |

Related: [8-Week RAG Challenge](https://github.com/surender98/8-Weeks-RAG), every layer of a retrieval-augmented generation system built from scratch.
