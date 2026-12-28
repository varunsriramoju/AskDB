# AskDB

AskDB is a simple web app where you ask a question in plain English about the **Olist Brazilian e-commerce** dataset and see the generated PostgreSQL query and its result table.

Built as a clean, easy-to-explain version 1 portfolio project using Python, FastAPI, Pydantic, SQLAlchemy, local PostgreSQL 17 on Windows (no Docker), sqlglot, pytest, plain HTML/CSS/JS, and the Gemini API.

## Architecture

```mermaid
flowchart LR
    User["Browser (HTML / CSS / JS)"] -->|"POST /ask"| API["FastAPI App (uvicorn)"]
    API -->|"check limit"| RL["Rate Limiter (10/min/IP)"]
    API -->|"question + schema notes only"| LLM["Gemini API"]
    LLM -->|"SQL or unanswerable"| API
    API -->|"AST check + allowlist"| Val["sqlglot Validator"]
    Val -->|"single safe SELECT"| Reader["askdb_reader (SELECT only)"]
    Reader -->|"READ ONLY tx, 5s timeout"| DB[("PostgreSQL 17: public.*")]
    API -->|"audit log"| Logger["askdb_logger (INSERT only)"]
    Logger --> LogDB[("PostgreSQL 17: logs.query_logs")]
```

## Quick Start (Windows, Local PostgreSQL 17)

### Prerequisites
- **Python 3.10+** (tested with Python 3.13)
- **PostgreSQL 17** installed locally on Windows
- A **Gemini API key**

### 1. Make sure PostgreSQL 17 is running
In PowerShell:
```powershell
Get-Service postgresql-x64-17
```
If its status is `Stopped`, start it (may require an **Administrator** PowerShell window):
```powershell
Start-Service postgresql-x64-17
```

### 2. Place the Olist CSV files in `data\`
Download the [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) from Kaggle and put these 6 files inside `data\`:
- `olist_customers_dataset.csv`
- `olist_orders_dataset.csv`
- `olist_order_items_dataset.csv`
- `olist_products_dataset.csv`
- `olist_order_payments_dataset.csv`
- `product_category_name_translation.csv`

*(Do not commit the CSV files — they are already ignored in `.gitignore`.)*

### 3. Create a virtual environment and install dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 4. Configure `.env`
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
Edit `.env` and fill in:
- `DB_HOST` (default: `localhost`)
- `DB_PORT` (default: `5432`)
- `POSTGRES_DB` (default: `askdb`)
- `POSTGRES_USER` (default: `postgres`)
- `POSTGRES_PASSWORD` (your local PostgreSQL admin password)
- `READER_DB_PASSWORD` (choose a strong password for the read-only query user)
- `LOGGER_DB_PASSWORD` (choose a strong password for the separate log-writer user)
- `GEMINI_API_KEY` (your Gemini API key)
- `GEMINI_MODEL` (default: `gemini-3.5-flash-lite`)

### 5. Set up the database and load the CSVs
```powershell
.\.venv\Scripts\python.exe db\setup_db.py
```
`db\setup_db.py` is safe to run multiple times and **never drops existing databases**:
1. Creates the `askdb` database only if it does not already exist.
2. Creates the 6 Olist tables, indexes, and `logs.query_logs` if missing.
3. Creates (or updates passwords and resets least-privilege grants for) two separate roles:
   - `askdb_reader`: `SELECT` only on the 6 Olist tables, read-only default, 5s timeout, no access to `logs`.
   - `askdb_logger`: `INSERT` only into `logs.query_logs`, no access to the Olist tables.
4. Loads the 6 CSV files from `data\` using `COPY` (skips any table that already has rows).

### 6. Start the web app
```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload
```
Open **http://127.0.0.1:8000** in your browser.

## API Endpoints

| Endpoint | Method | Returns |
| --- | --- | --- |
| `/ask` | `POST` | `status`, `sql`, `columns`, `rows`, `message` |
| `/examples` | `GET` | `examples` (5 sample questions) |
| `/health` | `GET` | `status`, `database` |

Example request in PowerShell:
```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/ask `
  -ContentType "application/json" `
  -Body '{"question": "Which 5 customer states have the highest number of orders?"}'
```

## Safety Design

AskDB uses multiple independent layers of defense:

1. **No table rows sent to the LLM** — `app/schema_context.py` only sends table definitions, relationships, and short factual notes about column meanings and value sets.
2. **sqlglot AST validation (`app/validator.py`)** — Parses the query with the PostgreSQL dialect and allows **exactly one** read query (`SELECT`, `UNION`, `INTERSECT`, or `EXCEPT`). It rejects:
   - Writes and schema changes (`INSERT`, `UPDATE`, `DELETE`, `MERGE`, `TRUNCATE`, `COPY`, `CREATE`, `ALTER`, `DROP`, `GRANT`, `REVOKE`, `EXPLAIN`, `SET`, `SHOW`, etc.)
   - Data-modifying CTEs (`WITH d AS (DELETE ... RETURNING *) SELECT ...`)
   - `SELECT INTO`
   - Row-locking clauses (`FOR UPDATE`, `FOR NO KEY UPDATE`, `FOR SHARE`, `FOR KEY SHARE`)
   - Multiple/stacked statements
   - System catalogs (`pg_catalog.*`, `information_schema.*`, `pg_*`)
   - Any table outside the 6-table allowlist (including `logs.query_logs`)
   - Dangerous or metadata-leaking functions (`pg_*`, `dblink`, `lo_import`/`lo_export`, `set_config`, `current_setting`, `nextval`/`setval`, `version()`, `current_user`, `session_user`, `current_role`, `system_user`, `current_catalog`, `user`, etc.)
3. **Least-privilege query user (`askdb_reader`)** — Can only `SELECT` the 6 loaded Olist tables. It has no access to the `logs` schema or `logs.query_logs`. Role defaults also enforce `default_transaction_read_only = on` and `statement_timeout = '5s'`.
4. **Per-query transaction safeguards** — Every user query executes inside `SET LOCAL transaction_read_only = on` with `SET LOCAL statement_timeout = 5000` (5 seconds) and caps output at 200 rows.
5. **Separated logging user (`askdb_logger`)** — Writes request logs (`question`, `sql_query`, `status`, `duration_ms`, `created_at`) using `INSERT` only on `logs.query_logs`. It has no access to the Olist data tables and cannot read, update, or delete logs. The FastAPI app never reads or uses `POSTGRES_PASSWORD`.
6. **Secrets & rate limiting** — All secrets live in `.env` (gitignored). An in-memory sliding-window limiter caps each visitor IP to **10 questions per minute** (`HTTP 429`).

## Running Tests

Tests do **not** call the real Gemini API or require a live database:

```powershell
.\.venv\Scripts\pytest.exe -v
```

## Running the 15-Question Evaluation

With local PostgreSQL running, data loaded, and `GEMINI_API_KEY` set in `.env`:

```powershell
.\.venv\Scripts\python.exe eval\run_eval.py
```

The script compares the app's generated SQL results against expected SQL queries for 15 questions and prints the score (target: **at least 12/15**).

## Project Structure

```
app/
  config.py          # Environment settings via Pydantic
  db.py              # Separate reader and logger SQLAlchemy engines
  examples.py        # 5 example questions
  llm.py             # Gemini REST API client
  main.py            # FastAPI routes and static file serving
  rate_limit.py      # 10 req/min per-IP sliding-window limiter
  schema_context.py  # Schema and column notes (never rows)
  validator.py       # sqlglot AST validator and allowlist
db/
  setup_db.py        # Idempotent local PostgreSQL setup and CSV loader
eval/
  eval_questions.json
  run_eval.py
static/
  index.html
  style.css
  app.js
tests/
  conftest.py
  test_api.py
  test_rate_limit.py
  test_setup_db.py
  test_validator.py
```

## Data Credit & License

Dataset: [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) on Kaggle.

License: **CC BY-NC-SA 4.0** (Attribution-NonCommercial-ShareAlike 4.0 International). Only 6 tables are loaded: `customers`, `orders`, `order_items`, `products`, `order_payments`, and `product_category_name_translation`. The raw CSV files are not committed to this repository.

## Known Limits (Version 1)

- No authentication/login, deployment setup, charts, follow-up questions, other databases, or non-English languages (out of scope for v1).
- In-memory rate limiting resets on app restart and uses the direct client IP (`request.client.host`), so it is designed for single-instance local runs rather than behind a multi-worker proxy.
- Single-pass SQL generation (no automatic retry/self-correction loop if the LLM writes a minor SQL error).
- Only the 6 required Olist tables are loaded; questions about reviews, seller locations, or geolocation cannot be answered.
- `product_name_lenght` and `product_description_lenght` keep the original Olist CSV spelling (`lenght`).
- Two product categories (`pc_gamer` and `portateis_cozinha_e_preparadores_de_alimentos`) do not have entries in `product_category_name_translation`, so queries should use `LEFT JOIN`.
