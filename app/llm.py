"""LLM client for converting natural-language questions to PostgreSQL SQL.

Uses the Gemini REST API via httpx. The LLM only ever receives the question,
table schema, and short column notes — never any database rows.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx

from app.config import Settings
from app.schema_context import SCHEMA_CONTEXT

SYSTEM_PROMPT = f"""You are AskDB, a careful PostgreSQL query generator for the Olist e-commerce database.

Schema and column notes:
{SCHEMA_CONTEXT}

Rules:
1. Return ONLY a single JSON object with keys:
   - "answerable": boolean
   - "sql": string or null (exactly one PostgreSQL SELECT query, no trailing semicolon)
   - "message": string (short explanation if not answerable, otherwise empty string)
2. Use only the 6 tables and columns listed in the schema above.
3. Never write INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, SELECT INTO, FOR UPDATE, or system catalog queries.
4. If the question cannot be answered from the given schema (for example, it asks about reviews, seller names/cities, geolocation coordinates, customer names/emails, or unrelated topics), set "answerable": false, "sql": null, and explain briefly in "message".
5. When the user asks for "top N", include ORDER BY and LIMIT N. For un-limited listings, prefer LIMIT 200.
6. Use PostgreSQL syntax (e.g., DATE_TRUNC, TO_CHAR, EXTRACT, CAST/::).
"""


@dataclass
class LLMResult:
    answerable: bool
    sql: str | None = None
    message: str = ""


class LLMError(RuntimeError):
    """Raised when the LLM API call fails or returns an unusable response."""


def _parse_llm_json(text: str) -> LLMResult:
    """Parse the JSON object returned by the LLM (tolerating markdown fences)."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError(f"LLM did not return valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise LLMError("LLM response JSON was not an object.")

    answerable = bool(data.get("answerable", False))
    raw_sql = data.get("sql")
    message = str(data.get("message") or "").strip()

    if not answerable:
        return LLMResult(
            answerable=False,
            sql=None,
            message=message or "This question cannot be answered from the available database tables.",
        )

    if not isinstance(raw_sql, str) or not raw_sql.strip():
        return LLMResult(
            answerable=False,
            sql=None,
            message=message or "The model did not produce a SQL query for this question.",
        )

    sql = raw_sql.strip().rstrip(";").strip()
    return LLMResult(answerable=True, sql=sql, message=message)


def generate_sql(question: str, settings: Settings) -> LLMResult:
    """Call the Gemini API to turn a question into a PostgreSQL query."""
    if not settings.gemini_api_key:
        raise LLMError("GEMINI_API_KEY is not configured in .env.")

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent"
    )
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [
            {
                "role": "user",
                "parts": [{"text": f"Question: {question}"}],
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": settings.gemini_api_key,
    }

    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            body = response.json()
    except httpx.HTTPStatusError as exc:
        raise LLMError(
            f"Gemini API returned HTTP {exc.response.status_code}."
        ) from exc
    except httpx.RequestError as exc:
        raise LLMError(f"Could not reach Gemini API: {exc}") from exc

    try:
        text = body["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("Unexpected response format from Gemini API.") from exc

    return _parse_llm_json(text)
