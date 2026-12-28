"""FastAPI entry point for AskDB."""

from __future__ import annotations

import logging
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError

from app.config import get_settings
from app.db import (
    check_db_health,
    create_logger_engine,
    create_reader_engine,
    execute_read_query,
    write_query_log,
)
from app.examples import EXAMPLE_QUESTIONS
from app.llm import LLMError, generate_sql
from app.rate_limit import RateLimiter
from app.validator import validate_sql

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="AskDB", version="1.0.0")

# Mount static assets (CSS, JS)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)


class AskResponse(BaseModel):
    status: str  # "ok", "blocked", "unanswerable", "error", "rate_limited"
    sql: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    message: str = ""


class ExamplesResponse(BaseModel):
    examples: list[str]


class HealthResponse(BaseModel):
    status: str
    database: str


@lru_cache
def _get_reader_engine():
    return create_reader_engine(get_settings())


@lru_cache
def _get_logger_engine():
    return create_logger_engine(get_settings())


_rate_limiter = RateLimiter(
    max_requests=get_settings().rate_limit_per_minute,
    window_seconds=60,
)


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health", response_model=HealthResponse)
def health() -> JSONResponse:
    db_ok = check_db_health(_get_reader_engine())
    payload = HealthResponse(
        status="ok" if db_ok else "degraded",
        database="connected" if db_ok else "unreachable",
    )
    status_code = 200 if db_ok else 503
    return JSONResponse(status_code=status_code, content=payload.model_dump())


@app.get("/examples", response_model=ExamplesResponse)
def examples() -> ExamplesResponse:
    return ExamplesResponse(examples=EXAMPLE_QUESTIONS)


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest, request: Request) -> JSONResponse:
    start = time.perf_counter()
    settings = get_settings()
    question = body.question.strip()

    if not question:
        resp = AskResponse(
            status="error",
            message="Please enter a question (1 to 500 characters).",
        )
        return JSONResponse(status_code=422, content=resp.model_dump())

    allowed, retry_after = _rate_limiter.is_allowed(_client_ip(request))
    if not allowed:
        duration_ms = (time.perf_counter() - start) * 1000
        write_query_log(_get_logger_engine(), question, None, "rate_limited", duration_ms)
        resp = AskResponse(
            status="rate_limited",
            message=(
                f"Rate limit exceeded (max {settings.rate_limit_per_minute} "
                f"questions per minute). Try again in {retry_after}s."
            ),
        )
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(retry_after)},
            content=resp.model_dump(),
        )

    generated_sql: str | None = None

    def _finish(resp: AskResponse, http_status: int = 200) -> JSONResponse:
        duration_ms = (time.perf_counter() - start) * 1000
        write_query_log(
            _get_logger_engine(),
            question,
            resp.sql if resp.sql is not None else generated_sql,
            resp.status,
            duration_ms,
        )
        return JSONResponse(status_code=http_status, content=resp.model_dump())

    # Step 1: Ask the LLM to produce one PostgreSQL query (or say unanswerable).
    try:
        llm_result = generate_sql(question, settings)
    except LLMError as exc:
        logger.warning("LLM error: %s", exc)
        return _finish(
            AskResponse(
                status="error",
                message=f"Could not generate SQL right now: {exc}",
            ),
            http_status=502,
        )

    if not llm_result.answerable or not llm_result.sql:
        return _finish(
            AskResponse(
                status="unanswerable",
                message=llm_result.message
                or "This question cannot be answered with the loaded Olist tables.",
            )
        )

    generated_sql = llm_result.sql

    # Step 2: Validate the SQL strictly with sqlglot before executing.
    validation = validate_sql(generated_sql)
    if not validation.valid or not validation.sql:
        return _finish(
            AskResponse(
                status="blocked",
                sql=generated_sql,
                message=f"Query blocked for safety: {validation.reason}",
            )
        )

    safe_sql = validation.sql

    # Step 3: Execute with the least-privilege reader user (read-only tx, 5s timeout).
    try:
        columns, rows, truncated = execute_read_query(
            _get_reader_engine(),
            safe_sql,
            timeout_seconds=settings.query_timeout_seconds,
            max_rows=settings.max_result_rows,
        )
    except OperationalError as exc:
        msg = str(exc.orig or exc).lower()
        if "statement timeout" in msg or "canceling statement" in msg:
            return _finish(
                AskResponse(
                    status="error",
                    sql=safe_sql,
                    message=(
                        f"Query timed out after {settings.query_timeout_seconds} seconds. "
                        "Try asking a narrower question."
                    ),
                )
            )
        logger.warning("DB operational error: %s", exc)
        return _finish(
            AskResponse(
                status="error",
                sql=safe_sql,
                message="Database error while running the query.",
            )
        )
    except ProgrammingError as exc:
        logger.warning("DB programming error: %s", exc)
        return _finish(
            AskResponse(
                status="error",
                sql=safe_sql,
                message="The generated SQL failed to run on PostgreSQL.",
            )
        )
    except SQLAlchemyError as exc:
        logger.warning("DB error: %s", exc)
        return _finish(
            AskResponse(
                status="error",
                sql=safe_sql,
                message="Failed to execute the query.",
            )
        )

    message = f"Returned {len(rows)} row(s)."
    if truncated:
        message = (
            f"Showing the first {settings.max_result_rows} rows "
            f"(results were truncated at the {settings.max_result_rows}-row limit)."
        )

    return _finish(
        AskResponse(
            status="ok",
            sql=safe_sql,
            columns=columns,
            rows=rows,
            message=message,
        )
    )
