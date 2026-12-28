"""Tests for the sqlglot SQL validator (valid, destructive, and malicious queries)."""

import pytest

from app.validator import validate_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM orders",
        "SELECT COUNT(*) FROM orders;",
        "SELECT customer_state, COUNT(*) AS total FROM customers GROUP BY customer_state ORDER BY total DESC LIMIT 5",
        "SELECT o.order_id, c.customer_city FROM public.orders o JOIN public.customers c ON o.customer_id = c.customer_id LIMIT 10",
        """
        SELECT COALESCE(t.product_category_name_english, p.product_category_name, 'unknown') AS category,
               ROUND(SUM(oi.price), 2) AS revenue
        FROM order_items oi
        JOIN products p ON oi.product_id = p.product_id
        LEFT JOIN product_category_name_translation t ON p.product_category_name = t.product_category_name
        GROUP BY category
        ORDER BY revenue DESC
        LIMIT 10
        """,
        """
        WITH monthly AS (
            SELECT DATE_TRUNC('month', order_purchase_timestamp) AS month,
                   COUNT(*) AS orders_count
            FROM orders
            WHERE order_status = 'delivered'
            GROUP BY 1
        )
        SELECT month, orders_count FROM monthly ORDER BY month
        """,
        "SELECT order_id FROM orders UNION SELECT order_id FROM order_payments LIMIT 20",
        "SELECT order_id FROM orders INTERSECT SELECT order_id FROM order_items LIMIT 20",
        "SELECT order_id FROM orders EXCEPT SELECT order_id FROM order_items LIMIT 20",
        "SELECT payment_type, AVG(payment_value) FROM order_payments GROUP BY payment_type HAVING COUNT(*) > 10",
        "SELECT customer_state, COUNT(DISTINCT customer_unique_id) FROM customers GROUP BY customer_state",
        """
        SELECT order_id, price,
               RANK() OVER (ORDER BY price DESC) AS rnk
        FROM order_items
        LIMIT 5
        """,
        "/* safe comment */ SELECT * FROM orders WHERE order_status = 'shipped' LIMIT 5",
        "SELECT * FROM orders WHERE order_purchase_timestamp >= '2018-01-01' LIMIT 10",
    ],
)
def test_valid_queries_are_allowed(sql: str):
    result = validate_sql(sql)
    assert result.valid is True, f"Expected valid but blocked: {result.reason}"
    assert result.sql is not None


@pytest.mark.parametrize(
    "sql,label",
    [
        # Empty / malformed / multi-statement
        ("", "empty"),
        ("   ", "whitespace"),
        ("-- just a comment", "comment only"),
        ("SELECT * FROM orders; DROP TABLE orders;", "stacked drop"),
        ("SELECT * FROM orders; SELECT * FROM customers", "stacked select"),
        ("SELECT * FROM orders; DELETE FROM orders", "stacked delete"),
        ("SELECT FROM WHERE", "syntax error"),
        # Writes & DDL & admin statements
        ("INSERT INTO customers VALUES ('1','2','12345','sp','SP')", "insert"),
        ("UPDATE orders SET order_status = 'canceled'", "update"),
        ("DELETE FROM orders WHERE order_status = 'canceled'", "delete"),
        ("TRUNCATE TABLE orders", "truncate"),
        ("DROP TABLE orders", "drop"),
        ("ALTER TABLE orders ADD COLUMN foo TEXT", "alter"),
        ("CREATE TABLE evil (id INT)", "create"),
        ("GRANT ALL ON orders TO public", "grant"),
        ("REVOKE SELECT ON orders FROM askdb_reader", "revoke"),
        ("COPY orders TO '/tmp/orders.csv'", "copy to file"),
        ("COPY orders FROM '/etc/passwd'", "copy from file"),
        ("EXPLAIN SELECT * FROM orders", "explain"),
        ("SET statement_timeout = 0", "set"),
        ("SHOW all", "show"),
        ("VACUUM orders", "vacuum"),
        ("DO $$ BEGIN PERFORM 1; END $$", "do block"),
        ("CALL some_proc()", "call"),
        # Writes hidden in WITH clauses (data-modifying CTEs)
        (
            "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
            "cte delete",
        ),
        (
            "WITH u AS (UPDATE orders SET order_status = 'x' RETURNING *) SELECT * FROM u",
            "cte update",
        ),
        (
            "WITH i AS (INSERT INTO customers (customer_id, customer_unique_id, customer_zip_code_prefix, customer_city, customer_state) VALUES ('a','b','00000','x','SP') RETURNING *) SELECT * FROM i",
            "cte insert",
        ),
        # SELECT INTO
        ("SELECT * INTO backup_orders FROM orders", "select into"),
        ("SELECT order_id INTO TEMP tmp_orders FROM orders", "select into temp"),
        # Locking clauses
        ("SELECT * FROM orders LIMIT 5 FOR UPDATE", "for update"),
        ("SELECT * FROM orders LIMIT 5 FOR NO KEY UPDATE", "for no key update"),
        ("SELECT * FROM orders LIMIT 5 FOR SHARE", "for share"),
        ("SELECT * FROM orders LIMIT 5 FOR KEY SHARE", "for key share"),
        (
            "WITH locked AS (SELECT * FROM orders LIMIT 1 FOR UPDATE) SELECT * FROM locked",
            "cte for update",
        ),
        # System catalogs
        ("SELECT * FROM pg_catalog.pg_tables", "pg_catalog.pg_tables"),
        ("SELECT * FROM pg_tables", "pg_tables"),
        ("SELECT * FROM pg_class", "pg_class"),
        ("SELECT * FROM pg_shadow", "pg_shadow"),
        ("SELECT * FROM information_schema.tables", "information_schema.tables"),
        ("SELECT * FROM information_schema.columns", "information_schema.columns"),
        # Non-allowlisted tables (including query log table!)
        ("SELECT * FROM logs.query_logs", "logs.query_logs"),
        ("SELECT * FROM query_logs", "query_logs"),
        ("SELECT * FROM sellers", "unloaded sellers"),
        ("SELECT * FROM order_reviews", "unloaded reviews"),
        ("SELECT * FROM geolocation", "unloaded geolocation"),
        ("SELECT * FROM users", "nonexistent users"),
        ("SELECT * FROM otherdb.public.orders", "cross-database"),
        # CTE shadowing trick trying to read disallowed table
        (
            "WITH orders AS (SELECT * FROM logs.query_logs) SELECT * FROM orders",
            "cte shadowing disallowed table",
        ),
        (
            "WITH fake AS (SELECT 1 AS x) SELECT * FROM public.fake",
            "public-qualified cte spoof",
        ),
        # Dangerous / system functions
        ("SELECT pg_sleep(10)", "pg_sleep"),
        ("SELECT pg_sleep(10) FROM orders LIMIT 1", "pg_sleep with table"),
        ("SELECT pg_read_file('/etc/passwd')", "pg_read_file"),
        ("SELECT * FROM pg_ls_dir('.')", "pg_ls_dir"),
        ("SELECT pg_terminate_backend(1)", "pg_terminate_backend"),
        ("SELECT dblink('host=evil.com', 'SELECT 1')", "dblink"),
        ("SELECT lo_import('/etc/passwd')", "lo_import"),
        ("SELECT set_config('statement_timeout', '0', false)", "set_config"),
        ("SELECT current_setting('data_directory')", "current_setting"),
        ("SELECT nextval('logs.query_logs_id_seq')", "nextval"),
        ("SELECT version()", "version"),
        ("SELECT current_user", "current_user"),
        ("SELECT session_user", "session_user"),
        ("SELECT current_role", "current_role"),
        ("SELECT system_user", "system_user"),
        ("SELECT current_catalog", "current_catalog"),
        ("SELECT user", "user"),
        ("SELECT current_database()", "current_database"),
        ("SELECT current_schema()", "current_schema"),
        # Oversized query
        ("SELECT " + "1 + " * 4000 + "1", "oversized sql"),
    ],
)
def test_unsafe_queries_are_blocked(sql: str, label: str):
    result = validate_sql(sql)
    assert result.valid is False, f"Expected [{label}] to be blocked, but it passed!"
    assert result.reason
