"""API endpoint tests using mocked LLM and database (no real LLM calls)."""

from unittest.mock import patch

from fastapi.testclient import TestClient

from app.llm import LLMError, LLMResult, _parse_llm_json
from app.main import app

client = TestClient(app)


def test_examples_returns_five_questions():
    res = client.get("/examples")
    assert res.status_code == 200
    data = res.json()
    assert isinstance(data["examples"], list)
    assert len(data["examples"]) == 5


def test_health_ok_and_degraded():
    with patch("app.main.check_db_health", return_value=True):
        res = client.get("/health")
        assert res.status_code == 200
        assert res.json() == {"status": "ok", "database": "connected"}

    with patch("app.main.check_db_health", return_value=False):
        res = client.get("/health")
        assert res.status_code == 503
        assert res.json() == {"status": "degraded", "database": "unreachable"}


def test_ask_validates_question_length():
    res_empty = client.post("/ask", json={"question": ""})
    assert res_empty.status_code == 422

    res_long = client.post("/ask", json={"question": "a" * 501})
    assert res_long.status_code == 422


def test_ask_success_flow_logs_request():
    mock_llm = LLMResult(
        answerable=True,
        sql="SELECT customer_state, COUNT(*) AS orders FROM customers GROUP BY customer_state LIMIT 2",
    )
    with (
        patch("app.main.generate_sql", return_value=mock_llm),
        patch(
            "app.main.execute_read_query",
            return_value=(["customer_state", "orders"], [["SP", 41746], ["RJ", 12852]], False),
        ),
        patch("app.main.write_query_log") as mock_log,
    ):
        res = client.post("/ask", json={"question": "Top 2 states by orders?"})

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert "SELECT" in body["sql"]
    assert body["columns"] == ["customer_state", "orders"]
    assert body["rows"] == [["SP", 41746], ["RJ", 12852]]
    mock_log.assert_called_once()


def test_ask_unanswerable_flow():
    mock_llm = LLMResult(
        answerable=False,
        sql=None,
        message="Reviews are not loaded in this database.",
    )
    with (
        patch("app.main.generate_sql", return_value=mock_llm),
        patch("app.main.write_query_log") as mock_log,
    ):
        res = client.post("/ask", json={"question": "What is the average review score?"})

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "unanswerable"
    assert body["sql"] is None
    assert "Reviews" in body["message"]
    mock_log.assert_called_once()


def test_ask_blocks_unsafe_sql_without_executing():
    mock_llm = LLMResult(
        answerable=True,
        sql="WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
    )
    with (
        patch("app.main.generate_sql", return_value=mock_llm),
        patch("app.main.execute_read_query") as mock_exec,
        patch("app.main.write_query_log") as mock_log,
    ):
        res = client.post("/ask", json={"question": "Delete all orders"})

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "blocked"
    assert "blocked" in body["message"].lower()
    mock_exec.assert_not_called()
    mock_log.assert_called_once()


def test_ask_handles_llm_error():
    with (
        patch("app.main.generate_sql", side_effect=LLMError("API unavailable")),
        patch("app.main.write_query_log") as mock_log,
    ):
        res = client.post("/ask", json={"question": "How many orders?"})

    assert res.status_code == 502
    assert res.json()["status"] == "error"
    mock_log.assert_called_once()


def test_ask_enforces_rate_limit():
    mock_llm = LLMResult(answerable=True, sql="SELECT COUNT(*) FROM orders")
    with (
        patch("app.main.generate_sql", return_value=mock_llm),
        patch("app.main.execute_read_query", return_value=(["count"], [[99441]], False)),
        patch("app.main.write_query_log"),
    ):
        for _ in range(10):
            r = client.post("/ask", json={"question": "How many orders?"})
            assert r.status_code == 200

        blocked = client.post("/ask", json={"question": "How many orders?"})
        assert blocked.status_code == 429
        assert blocked.json()["status"] == "rate_limited"
        assert "Retry-After" in blocked.headers


def test_parse_llm_json_variants():
    parsed = _parse_llm_json('```json\n{"answerable": true, "sql": "SELECT 1;", "message": ""}\n```')
    assert parsed.answerable is True
    assert parsed.sql == "SELECT 1"

    unans = _parse_llm_json('{"answerable": false, "sql": null, "message": "No reviews table."}')
    assert unans.answerable is False
    assert unans.sql is None
    assert "No reviews" in unans.message
