"""Evaluate AskDB against 15 natural-language questions and expected SQL results.

Usage:
    python eval/run_eval.py

Requires:
    - PostgreSQL running with the 6 Olist tables loaded
    - .env configured with DB credentials and GEMINI_API_KEY
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Allow running directly as `python eval/run_eval.py`
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.db import create_reader_engine, execute_read_query
from app.llm import LLMError, generate_sql
from app.validator import validate_sql

EVAL_FILE = Path(__file__).resolve().parent / "eval_questions.json"
TARGET_SCORE = 12


def _normalize_cell(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, int):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        # Normalize timestamps like '2018-01-01T00:00:00' vs '2018-01'
        if len(stripped) >= 7 and stripped[4:5] == "-" and stripped[7:10] in ("-01", ""):
            return stripped[:7]
        return stripped.lower()
    return value


def _normalize_rows(rows: list[list[Any]]) -> list[tuple[Any, ...]]:
    return [tuple(_normalize_cell(c) for c in row) for row in rows]


def _results_match(expected: list[list[Any]], actual: list[list[Any]]) -> bool:
    exp_norm = _normalize_rows(expected)
    act_norm = _normalize_rows(actual)
    if len(exp_norm) != len(act_norm):
        return False
    # Exact row-by-row match first, then order-insensitive multiset match
    if exp_norm == act_norm:
        return True
    try:
        return sorted(exp_norm, key=str) == sorted(act_norm, key=str)
    except Exception:
        return False


def main() -> int:
    settings = get_settings()
    engine = create_reader_engine(settings)

    questions = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    passed = 0

    print(f"Running {len(questions)} evaluation questions (target: {TARGET_SCORE}/{len(questions)})...\n")

    for item in questions:
        qid = item["id"]
        question = item["question"]
        expected_sql = item["expected_sql"]

        try:
            _, exp_rows, _ = execute_read_query(
                engine, expected_sql, timeout_seconds=settings.query_timeout_seconds
            )
        except Exception as exc:
            print(f"[{qid:02d}] ERROR (expected SQL failed): {question}\n     {exc}")
            continue

        try:
            llm_result = generate_sql(question, settings)
        except LLMError as exc:
            print(f"[{qid:02d}] FAIL (LLM error): {question}\n     {exc}")
            continue

        if not llm_result.answerable or not llm_result.sql:
            print(f"[{qid:02d}] FAIL (unanswerable): {question}\n     {llm_result.message}")
            continue

        validation = validate_sql(llm_result.sql)
        if not validation.valid or not validation.sql:
            print(f"[{qid:02d}] FAIL (blocked): {question}\n     {validation.reason}")
            continue

        try:
            _, act_rows, _ = execute_read_query(
                engine, validation.sql, timeout_seconds=settings.query_timeout_seconds
            )
        except Exception as exc:
            print(f"[{qid:02d}] FAIL (SQL execution error): {question}\n     {exc}\n     SQL: {validation.sql}")
            continue

        if _results_match(exp_rows, act_rows):
            passed += 1
            print(f"[{qid:02d}] PASS: {question}")
        else:
            print(
                f"[{qid:02d}] FAIL (result mismatch): {question}\n"
                f"     SQL:      {validation.sql}\n"
                f"     Expected: {exp_rows[:3]}\n"
                f"     Actual:   {act_rows[:3]}"
            )

    print(f"\nScore: {passed}/{len(questions)} (target: >= {TARGET_SCORE})")
    return 0 if passed >= TARGET_SCORE else 1


if __name__ == "__main__":
    raise SystemExit(main())
