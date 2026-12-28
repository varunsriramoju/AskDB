"""SQL validation using sqlglot for PostgreSQL.

Ensures the generated query is strictly one read-only SELECT-style query
against only the allowlisted Olist tables.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.schema_context import ALLOWED_TABLES

MAX_SQL_LENGTH = 10_000

# Only these top-level statement AST types are permitted.
ALLOWED_ROOT_TYPES = (
    exp.Select,
    exp.Union,
    exp.Intersect,
    exp.Except,
)

# Forbidden node types anywhere in the AST (including inside CTEs or subqueries).
FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Create",
    "Alter",
    "Drop",
    "TruncateTable",
    "Command",
    "Copy",
    "Set",
    "Show",
    "Use",
    "Grant",
    "Revoke",
    "Commit",
    "Rollback",
    "Transaction",
    "Pragma",
    "Describe",
    "Explain",
    "Analyze",
    "Lock",
    "Unlock",
    "Refresh",
    "LoadData",
    "Call",
    "Execute",
    "PreparedStatement",
    "Declare",
    "Into",
    "CurrentUser",
    "CurrentSchema",
    "CurrentDatabase",
    "SessionUser",
)

FORBIDDEN_NODE_TYPES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name) for name in FORBIDDEN_NODE_NAMES if hasattr(exp, name)
)

# Functions that can access files, sleep/DoS, modify state, leak metadata, or open network links.
FORBIDDEN_VALUE_FUNCTIONS: frozenset[str] = frozenset(
    {
        "current_user",
        "session_user",
        "current_role",
        "system_user",
        "current_catalog",
        "user",
    }
)

FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "dblink_connect_u",
        "dblink_open",
        "dblink_fetch",
        "dblink_send_query",
        "dblink_get_result",
        "lo_import",
        "lo_export",
        "lo_unlink",
        "lo_create",
        "lo_creat",
        "lo_open",
        "lo_put",
        "lo_get",
        "lo_from_bytea",
        "lowrite",
        "loread",
        "set_config",
        "current_setting",
        "nextval",
        "setval",
        "currval",
        "lastval",
        "txid_current",
        "inet_server_addr",
        "inet_server_port",
        "inet_client_addr",
        "inet_client_port",
        "version",
        "current_database",
        "current_schema",
        "current_schemas",
        "current_user",
        "session_user",
        "system_user",
        "query_to_xml",
        "query_to_xml_and_xmlschema",
        "query_to_xmlschema",
        "table_to_xml",
        "table_to_xml_and_xmlschema",
        "database_to_xml",
        "database_to_xml_and_xmlschema",
        "schema_to_xml",
        "schema_to_xml_and_xmlschema",
        "cursor_to_xml",
        "brin_summarize_range",
        "gin_clean_pending_list",
    }
)


@dataclass
class ValidationResult:
    valid: bool
    sql: str | None = None
    reason: str | None = None


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return (node.name or "").lower()
    if hasattr(node, "sql_name"):
        try:
            return node.sql_name().lower()
        except Exception:
            pass
    return (node.key or "").lower()


def validate_sql(
    raw_sql: str,
    allowed_tables: frozenset[str] = ALLOWED_TABLES,
) -> ValidationResult:
    """Validate that `raw_sql` is a single safe PostgreSQL read query."""
    if not raw_sql or not raw_sql.strip():
        return ValidationResult(valid=False, reason="Empty SQL query.")

    sql = raw_sql.strip()
    if len(sql) > MAX_SQL_LENGTH:
        return ValidationResult(valid=False, reason="SQL query is too long.")

    try:
        statements = sqlglot.parse(sql, read="postgres")
    except ParseError as exc:
        return ValidationResult(valid=False, reason=f"Invalid SQL syntax: {exc}")

    non_empty = [stmt for stmt in statements if stmt is not None]
    if len(non_empty) == 0:
        return ValidationResult(valid=False, reason="No SQL statement found.")
    if len(non_empty) > 1:
        return ValidationResult(
            valid=False,
            reason="Only a single SQL query is allowed; multiple statements were detected.",
        )

    tree = non_empty[0]

    # 1. Must be a SELECT / set operation at the top level.
    if not isinstance(tree, ALLOWED_ROOT_TYPES):
        return ValidationResult(
            valid=False,
            reason="Only read-only SELECT queries are allowed.",
        )

    # 2. Reject forbidden statement/clause nodes anywhere (including inside CTEs).
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODE_TYPES):
            return ValidationResult(
                valid=False,
                reason=f"Blocked unsafe SQL construct: {node.__class__.__name__}.",
            )

        if isinstance(node, exp.Select):
            if node.args.get("into") is not None:
                return ValidationResult(
                    valid=False,
                    reason="SELECT INTO is not allowed.",
                )
            if node.args.get("locks"):
                return ValidationResult(
                    valid=False,
                    reason="Row-locking clauses (e.g., FOR UPDATE) are not allowed.",
                )

        if isinstance(node, exp.Column) and not node.table:
            col_name = (node.name or "").lower()
            if col_name in FORBIDDEN_VALUE_FUNCTIONS:
                return ValidationResult(
                    valid=False,
                    reason=f"System keyword '{col_name}' is not allowed.",
                )

    # 3. Block dangerous / system / side-effecting functions.
    for func in tree.find_all(exp.Func):
        name = _function_name(func)
        if not name:
            continue
        if name.startswith("pg_"):
            return ValidationResult(
                valid=False,
                reason=f"System function '{name}' is not allowed.",
            )
        if name in FORBIDDEN_FUNCTIONS:
            return ValidationResult(
                valid=False,
                reason=f"Function '{name}' is not allowed.",
            )

    # 4. Enforce table allowlist (accounting for CTE aliases).
    cte_names = {
        cte.alias_or_name.lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias_or_name
    }

    for table in tree.find_all(exp.Table):
        catalog = (table.catalog or "").lower()
        schema = (table.db or "").lower()
        name = (table.name or "").lower()

        if catalog:
            return ValidationResult(
                valid=False,
                reason=f"Cross-database reference '{table.sql()}' is not allowed.",
            )

        if schema and schema != "public":
            return ValidationResult(
                valid=False,
                reason=(
                    f"Schema '{schema}' is not allowed. "
                    "Only the allowed Olist tables may be queried."
                ),
            )

        if not name:
            # Table-valued function calls (e.g. unnest(...)) have no table name
            # and are already checked in the function check above.
            continue

        # Schema-qualified table (public.X) must always be a real allowlisted table.
        if schema == "public":
            if name not in allowed_tables:
                return ValidationResult(
                    valid=False,
                    reason=f"Table 'public.{name}' is not in the allowed table list.",
                )
            continue

        if name not in allowed_tables and name not in cte_names:
            return ValidationResult(
                valid=False,
                reason=f"Table '{name}' is not in the allowed table list.",
            )

    # Return normalized PostgreSQL SQL without trailing semicolons.
    cleaned_sql = tree.sql(dialect="postgres")
    return ValidationResult(valid=True, sql=cleaned_sql)
