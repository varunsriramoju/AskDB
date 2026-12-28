"""Database access layer with separate reader and logger connections.

- `reader_engine` uses `askdb_reader`, which can only SELECT the 6 Olist tables
  and runs every query inside a read-only transaction with a 5s timeout.
- `logger_engine` uses `askdb_logger`, which can only INSERT into `logs.query_logs`.
"""

from __future__ import annotations

import datetime as dt
import decimal
import logging
import uuid
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.config import Settings

logger = logging.getLogger(__name__)


def create_reader_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.reader_database_url(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )


def create_logger_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.logger_database_url(),
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=2,
    )


def _serialize_value(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    return value


def execute_read_query(
    engine: Engine,
    sql: str,
    timeout_seconds: int = 5,
    max_rows: int = 200,
) -> tuple[list[str], list[list[Any]], bool]:
    """Run a validated SELECT query in a read-only transaction with timeout.

    Returns (columns, rows, truncated).
    """
    timeout_ms = max(1, int(timeout_seconds) * 1000)

    with engine.begin() as conn:
        conn.execute(text("SET LOCAL transaction_read_only = on"))
        conn.execute(text(f"SET LOCAL statement_timeout = {timeout_ms}"))
        result = conn.execute(text(sql))
        columns = list(result.keys())
        fetched = result.fetchmany(max_rows + 1)

    truncated = len(fetched) > max_rows
    rows = [
        [_serialize_value(cell) for cell in row]
        for row in fetched[:max_rows]
    ]
    return columns, rows, truncated


def write_query_log(
    engine: Engine,
    question: str,
    sql_query: str | None,
    status: str,
    duration_ms: float,
) -> None:
    """Record a request in logs.query_logs using the separate logger user."""
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO logs.query_logs (question, sql_query, status, duration_ms)
                    VALUES (:question, :sql_query, :status, :duration_ms)
                    """
                ),
                {
                    "question": question,
                    "sql_query": sql_query,
                    "status": status,
                    "duration_ms": round(duration_ms, 2),
                },
            )
    except Exception as exc:
        # Never crash the user response if logging temporarily fails, but surface it.
        logger.warning("Failed to write query log: %s", exc)


def check_db_health(reader_engine: Engine) -> bool:
    """Return True if PostgreSQL is reachable via the reader connection."""
    try:
        with reader_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
