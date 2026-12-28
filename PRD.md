# AskDB: Product Requirements (version 1)

## Goal
A web app where a user asks a question in English and sees the SQL and the result from a PostgreSQL database. A portfolio project by a fresher, so the code must be simple enough to explain.

## Stack
Python 3, FastAPI, Pydantic, SQLAlchemy, PostgreSQL (installed locally on Windows, no Docker), sqlglot, pytest, plain HTML, CSS and JavaScript. One LLM provider (default: Gemini API). Model name and API key come from `.env`.

## Data
Olist Brazilian e-commerce CSVs from Kaggle, placed by the developer in `data/`. License: CC BY-NC-SA 4.0 (credit it in the README; never commit the CSVs).

Load only: customers, orders, order_items, products, order_payments, product_category_name_translation.

## Features
1. Question box (1 to 500 characters) with 5 example questions.
2. The LLM receives the question, table schema and short column notes. It never receives table rows.
3. The LLM returns one PostgreSQL query, or says the question cannot be answered.
4. The query is validated, then run.
5. The page shows the SQL and a result table (up to 200 rows).
6. Clear messages for blocked, unanswerable and failed queries.
7. Each request is logged: question, SQL, status, duration, time.

## API
| Endpoint | Returns |
| --- | --- |
| `POST /ask` | status, sql, columns, rows, message |
| `GET /examples` | example questions |
| `GET /health` | service status |

## Safety (must all hold)
- Queries run with a database user that can only SELECT the loaded Olist tables.
- sqlglot validation allows exactly one read query. Reject writes, schema changes, writes hidden in a WITH clause, SELECT INTO, locking clauses, system catalogs and tables not on the allowlist.
- Each query runs in a read-only transaction with a 5 second timeout.
- The query log is written by a separate database user. The query user cannot read it.
- Secrets live in `.env`, which is in `.gitignore`.
- 10 questions per minute per visitor.

## Done when
- The README steps set up and start the app on a clean Windows machine without Docker.
- Validator tests pass, including destructive and malicious queries. Tests do not call the real LLM.
- An evaluation script runs 15 questions against expected SQL results and prints the score. Target: at least 12 correct.
- The README has setup, a Mermaid architecture diagram, safety design, data credit and known limits.

## Not in version 1
Deployment, login, React, charts, follow-up questions, connecting other databases, other languages.
