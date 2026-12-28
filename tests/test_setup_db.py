"""Unit tests for db/setup_db.py (no live PostgreSQL required)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import psycopg
import pytest
from psycopg import sql

from db import setup_db


def _render(query) -> str:
    if isinstance(query, sql.Composable):
        return query.as_string(None)
    return str(query)


def _sample_config(tmp_path: Path) -> setup_db.SetupConfig:
    return setup_db.SetupConfig(
        host="localhost",
        port=5432,
        admin_db="postgres",
        target_db="askdb",
        admin_user="postgres",
        admin_password="admin-password",
        reader_user="askdb_reader",
        reader_password="reader-password",
        logger_user="askdb_logger",
        logger_password="logger-password",
        query_timeout_seconds=5,
        data_dir=tmp_path,
    )


def _mock_connect(fetchone_values=None):
    cur = MagicMock()
    cur.fetchone.side_effect = list(fetchone_values or [])
    cur.__enter__.return_value = cur
    cur.__exit__.return_value = False

    copy_ctx = MagicMock()
    copy_ctx.__enter__.return_value = copy_ctx
    copy_ctx.__exit__.return_value = False
    cur.copy.return_value = copy_ctx

    conn = MagicMock()
    conn.cursor.return_value = cur
    conn.__enter__.return_value = conn
    conn.__exit__.return_value = False
    return conn, cur, copy_ctx


def test_only_six_olist_tables_configured():
    table_names = [t[0] for t in setup_db.TABLES]
    assert table_names == [
        "customers",
        "orders",
        "product_category_name_translation",
        "products",
        "order_items",
        "order_payments",
    ]


def test_load_config_requires_env_passwords(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for key in ("POSTGRES_PASSWORD", "READER_DB_PASSWORD", "LOGGER_DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("DB_HOST=localhost\nDB_PORT=5432\n", encoding="utf-8")

    with pytest.raises(ValueError, match="POSTGRES_PASSWORD"):
        setup_db.load_config(env_file)


def test_load_config_rejects_same_reader_and_logger_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    for key in ("READER_DB_USER", "LOGGER_DB_USER", "POSTGRES_PASSWORD", "READER_DB_PASSWORD", "LOGGER_DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "POSTGRES_PASSWORD=a\n"
        "READER_DB_USER=same_user\n"
        "READER_DB_PASSWORD=b\n"
        "LOGGER_DB_USER=same_user\n"
        "LOGGER_DB_PASSWORD=c\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="must be different"):
        setup_db.load_config(env_file)


def test_load_config_reads_host_port_and_passwords_from_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    for key in (
        "DB_HOST",
        "DB_PORT",
        "POSTGRES_DB",
        "POSTGRES_ADMIN_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "READER_DB_USER",
        "READER_DB_PASSWORD",
        "LOGGER_DB_USER",
        "LOGGER_DB_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "DB_HOST=127.0.0.1\n"
        "DB_PORT=5433\n"
        "POSTGRES_DB=my_askdb\n"
        "POSTGRES_USER=my_admin\n"
        "POSTGRES_PASSWORD=pw_admin\n"
        "READER_DB_USER=my_reader\n"
        "READER_DB_PASSWORD=pw_reader\n"
        "LOGGER_DB_USER=my_logger\n"
        "LOGGER_DB_PASSWORD=pw_logger\n",
        encoding="utf-8",
    )

    cfg = setup_db.load_config(env_file)
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 5433
    assert cfg.target_db == "my_askdb"
    assert cfg.admin_user == "my_admin"
    assert cfg.admin_password == "pw_admin"
    assert cfg.reader_user == "my_reader"
    assert cfg.reader_password == "pw_reader"
    assert cfg.logger_user == "my_logger"
    assert cfg.logger_password == "pw_logger"


def test_ensure_database_creates_only_when_missing(tmp_path: Path):
    cfg = _sample_config(tmp_path)

    # First run: database does not exist yet
    conn1, cur1, _ = _mock_connect(fetchone_values=[None])
    with patch.object(psycopg, "connect", return_value=conn1):
        setup_db.ensure_database(cfg)
    executed1 = [_render(call.args[0]) for call in cur1.execute.call_args_list]
    assert any('CREATE DATABASE "askdb"' in q for q in executed1)
    assert not any("DROP DATABASE" in q.upper() for q in executed1)

    # Second run: database already exists -> must NOT create or drop it
    conn2, cur2, _ = _mock_connect(fetchone_values=[(1,)])
    with patch.object(psycopg, "connect", return_value=conn2):
        setup_db.ensure_database(cfg)
    executed2 = [_render(call.args[0]) for call in cur2.execute.call_args_list]
    assert not any("CREATE DATABASE" in q.upper() for q in executed2)
    assert not any("DROP DATABASE" in q.upper() for q in executed2)


def test_ensure_roles_is_idempotent_and_least_privilege(tmp_path: Path):
    cfg = _sample_config(tmp_path)

    # Existing roles case (second run)
    _, cur, _ = _mock_connect(fetchone_values=[(1,), (1,)])
    setup_db.ensure_roles(cur, cfg)
    executed = [_render(call.args[0]) for call in cur.execute.call_args_list]

    assert any('ALTER ROLE "askdb_reader" WITH LOGIN PASSWORD' in q for q in executed)
    assert any('ALTER ROLE "askdb_logger" WITH LOGIN PASSWORD' in q for q in executed)
    assert not any("CREATE ROLE" in q for q in executed)
    assert any('REVOKE ALL ON SCHEMA logs FROM "askdb_reader"' in q for q in executed)
    assert any('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "askdb_logger"' in q for q in executed)
    assert any('ALTER ROLE "askdb_reader" SET default_transaction_read_only = on' in q for q in executed)
    assert any('ALTER ROLE "askdb_reader" SET statement_timeout = \'5s\'' in q for q in executed)
    assert any('GRANT SELECT ON TABLE' in q and 'TO "askdb_reader"' in q for q in executed)
    assert any('GRANT INSERT ON TABLE logs.query_logs TO "askdb_logger"' in q for q in executed)
    assert not any("DROP ROLE" in q.upper() for q in executed)


def test_ensure_roles_creates_missing_roles(tmp_path: Path):
    cfg = _sample_config(tmp_path)
    _, cur, _ = _mock_connect(fetchone_values=[None, None])
    setup_db.ensure_roles(cur, cfg)
    executed = [_render(call.args[0]) for call in cur.execute.call_args_list]
    assert any('CREATE ROLE "askdb_reader" LOGIN PASSWORD' in q for q in executed)
    assert any('CREATE ROLE "askdb_logger" LOGIN PASSWORD' in q for q in executed)


def test_schema_uses_if_not_exists_and_no_drops():
    upper = setup_db.SCHEMA_SQL.upper()
    assert "DROP " not in upper
    assert "TRUNCATE " not in upper
    assert upper.count("CREATE TABLE IF NOT EXISTS") == 7  # 6 Olist + logs.query_logs
    assert "CREATE SCHEMA IF NOT EXISTS LOGS" in upper


def test_load_csvs_skips_populated_tables_and_strips_bom(tmp_path: Path):
    # Create only the customers CSV (with UTF-8 BOM); others already populated
    csv_file = tmp_path / "olist_customers_dataset.csv"
    csv_file.write_bytes(b"\xef\xbb\xbfcustomer_id,customer_unique_id,customer_zip_code_prefix,customer_city,customer_state\n1,u1,12345,sp,SP\n")

    # Fetchone order: customers=0, loaded count=1, remaining 5 tables=10
    conn, cur, copy_ctx = _mock_connect(fetchone_values=[(0,), (1,), (10,), (10,), (10,), (10,), (10,)])
    setup_db.load_csvs(conn, cur, tmp_path)

    assert cur.copy.call_count == 1
    written = copy_ctx.write.call_args[0][0]
    assert not written.startswith(b"\xef\xbb\xbf")
    assert written.startswith(b"customer_id,")
