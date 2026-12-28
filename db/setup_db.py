"""Set up the local PostgreSQL database for AskDB (no Docker required).

What this script does (all steps are safe to run multiple times):
1. Creates the target database if it does not already exist (never drops databases).
2. Creates the 6 Olist tables, indexes, and logs.query_logs table if missing.
3. Creates or updates the two least-privilege roles:
   - reader role (default: askdb_reader): SELECT only on the 6 Olist tables,
     default_transaction_read_only = on, statement_timeout = '5s'.
   - logger role (default: askdb_logger): INSERT only into logs.query_logs,
     no access to the Olist tables and cannot read/update/delete logs.
4. Loads the 6 Olist CSV files from data/ using COPY (only into empty tables).

Usage:
    python db/setup_db.py
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

import psycopg
from dotenv import load_dotenv
from psycopg import sql

ROOT_DIR = Path(__file__).resolve().parent.parent

# Load order respects foreign keys (customers -> orders -> items/payments).
TABLES: list[tuple[str, str, list[str]]] = [
    (
        "customers",
        "olist_customers_dataset.csv",
        [
            "customer_id",
            "customer_unique_id",
            "customer_zip_code_prefix",
            "customer_city",
            "customer_state",
        ],
    ),
    (
        "orders",
        "olist_orders_dataset.csv",
        [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
    ),
    (
        "product_category_name_translation",
        "product_category_name_translation.csv",
        [
            "product_category_name",
            "product_category_name_english",
        ],
    ),
    (
        "products",
        "olist_products_dataset.csv",
        [
            "product_id",
            "product_category_name",
            "product_name_lenght",
            "product_description_lenght",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ],
    ),
    (
        "order_items",
        "olist_order_items_dataset.csv",
        [
            "order_id",
            "order_item_id",
            "product_id",
            "seller_id",
            "shipping_limit_date",
            "price",
            "freight_value",
        ],
    ),
    (
        "order_payments",
        "olist_order_payments_dataset.csv",
        [
            "order_id",
            "payment_sequential",
            "payment_type",
            "payment_installments",
            "payment_value",
        ],
    ),
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public.customers (
    customer_id              TEXT PRIMARY KEY,
    customer_unique_id       TEXT NOT NULL,
    customer_zip_code_prefix VARCHAR(5) NOT NULL,
    customer_city            TEXT NOT NULL,
    customer_state           CHAR(2) NOT NULL
);

CREATE TABLE IF NOT EXISTS public.orders (
    order_id                      TEXT PRIMARY KEY,
    customer_id                   TEXT NOT NULL REFERENCES public.customers (customer_id),
    order_status                  TEXT NOT NULL,
    order_purchase_timestamp      TIMESTAMP NOT NULL,
    order_approved_at             TIMESTAMP,
    order_delivered_carrier_date  TIMESTAMP,
    order_delivered_customer_date TIMESTAMP,
    order_estimated_delivery_date TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS public.product_category_name_translation (
    product_category_name         TEXT PRIMARY KEY,
    product_category_name_english TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS public.products (
    product_id                 TEXT PRIMARY KEY,
    product_category_name      TEXT,
    product_name_lenght        INTEGER,
    product_description_lenght INTEGER,
    product_photos_qty         INTEGER,
    product_weight_g           INTEGER,
    product_length_cm          INTEGER,
    product_height_cm          INTEGER,
    product_width_cm           INTEGER
);

CREATE TABLE IF NOT EXISTS public.order_items (
    order_id            TEXT NOT NULL REFERENCES public.orders (order_id),
    order_item_id       INTEGER NOT NULL,
    product_id          TEXT NOT NULL REFERENCES public.products (product_id),
    seller_id           TEXT NOT NULL,
    shipping_limit_date TIMESTAMP NOT NULL,
    price               NUMERIC(10, 2) NOT NULL,
    freight_value       NUMERIC(10, 2) NOT NULL,
    PRIMARY KEY (order_id, order_item_id)
);

CREATE TABLE IF NOT EXISTS public.order_payments (
    order_id             TEXT NOT NULL REFERENCES public.orders (order_id),
    payment_sequential   INTEGER NOT NULL,
    payment_type         TEXT NOT NULL,
    payment_installments INTEGER NOT NULL,
    payment_value        NUMERIC(10, 2) NOT NULL,
    PRIMARY KEY (order_id, payment_sequential)
);

CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON public.orders (customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_purchase_ts ON public.orders (order_purchase_timestamp);
CREATE INDEX IF NOT EXISTS idx_orders_status ON public.orders (order_status);
CREATE INDEX IF NOT EXISTS idx_order_items_product_id ON public.order_items (product_id);
CREATE INDEX IF NOT EXISTS idx_products_category_name ON public.products (product_category_name);
CREATE INDEX IF NOT EXISTS idx_customers_state ON public.customers (customer_state);

CREATE SCHEMA IF NOT EXISTS logs;

CREATE TABLE IF NOT EXISTS logs.query_logs (
    id          BIGSERIAL PRIMARY KEY,
    question    TEXT NOT NULL,
    sql_query   TEXT,
    status      TEXT NOT NULL,
    duration_ms DOUBLE PRECISION NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


@dataclass(frozen=True)
class SetupConfig:
    host: str
    port: int
    admin_db: str
    target_db: str
    admin_user: str
    admin_password: str
    reader_user: str
    reader_password: str
    logger_user: str
    logger_password: str
    query_timeout_seconds: int
    data_dir: Path


def _require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(
            f"Missing required setting '{name}'. "
            "Copy .env.example to .env and fill in the values."
        )
    return value


def load_config(env_path: Path | None = None) -> SetupConfig:
    load_dotenv(env_path or (ROOT_DIR / ".env"), override=False)

    reader_user = os.getenv("READER_DB_USER", "askdb_reader").strip()
    logger_user = os.getenv("LOGGER_DB_USER", "askdb_logger").strip()
    if reader_user == logger_user:
        raise ValueError("READER_DB_USER and LOGGER_DB_USER must be different users.")

    return SetupConfig(
        host=os.getenv("DB_HOST", "localhost").strip() or "localhost",
        port=int(os.getenv("DB_PORT", "5432")),
        admin_db=os.getenv("POSTGRES_ADMIN_DB", "postgres").strip() or "postgres",
        target_db=os.getenv("POSTGRES_DB", "askdb").strip() or "askdb",
        admin_user=os.getenv("POSTGRES_USER", "postgres").strip() or "postgres",
        admin_password=_require_env("POSTGRES_PASSWORD"),
        reader_user=reader_user,
        reader_password=_require_env("READER_DB_PASSWORD"),
        logger_user=logger_user,
        logger_password=_require_env("LOGGER_DB_PASSWORD"),
        query_timeout_seconds=max(1, int(os.getenv("QUERY_TIMEOUT_SECONDS", "5"))),
        data_dir=Path(os.getenv("DATA_DIR", str(ROOT_DIR / "data"))),
    )


def _dsn(host: str, port: int, dbname: str, user: str, password: str) -> str:
    return (
        f"postgresql://{quote_plus(user)}:{quote_plus(password)}"
        f"@{host}:{port}/{quote_plus(dbname)}"
    )


def ensure_database(cfg: SetupConfig) -> None:
    """Create the target database if it does not exist. Never drops anything."""
    admin_dsn = _dsn(cfg.host, cfg.port, cfg.admin_db, cfg.admin_user, cfg.admin_password)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (cfg.target_db,))
            if cur.fetchone():
                print(f"[skip] database '{cfg.target_db}' already exists")
                return

            cur.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cfg.target_db))
            )
            print(f"[done] created database '{cfg.target_db}'")


def ensure_schema(cur: psycopg.Cursor) -> None:
    """Create the 6 Olist tables, indexes, and logs.query_logs if missing."""
    cur.execute(SCHEMA_SQL)
    print("[done] tables and logs schema ensured")


def _ensure_role(cur: psycopg.Cursor, username: str, password: str) -> None:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (username,))
    if cur.fetchone():
        cur.execute(
            sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                sql.Identifier(username), sql.Literal(password)
            )
        )
        print(f"[skip] role '{username}' already exists (password synced)")
    else:
        cur.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(username), sql.Literal(password)
            )
        )
        print(f"[done] created role '{username}'")


def ensure_roles(cur: psycopg.Cursor, cfg: SetupConfig) -> None:
    """Create/update separate least-privilege reader and logger roles."""
    db_id = sql.Identifier(cfg.target_db)
    reader_id = sql.Identifier(cfg.reader_user)
    logger_id = sql.Identifier(cfg.logger_user)

    # Lock down PUBLIC defaults.
    cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(db_id))
    cur.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    cur.execute("REVOKE ALL ON SCHEMA logs FROM PUBLIC")
    cur.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC")
    cur.execute("REVOKE ALL ON ALL TABLES IN SCHEMA logs FROM PUBLIC")

    # Create or sync both roles.
    _ensure_role(cur, cfg.reader_user, cfg.reader_password)
    _ensure_role(cur, cfg.logger_user, cfg.logger_password)

    # Reset grants on both roles so re-runs always keep least privilege.
    cur.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(reader_id))
    cur.execute(sql.SQL("REVOKE ALL ON SCHEMA logs FROM {}").format(reader_id))
    cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(reader_id))
    cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA logs FROM {}").format(reader_id))

    cur.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(logger_id))
    cur.execute(sql.SQL("REVOKE ALL ON SCHEMA logs FROM {}").format(logger_id))
    cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(logger_id))
    cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA logs FROM {}").format(logger_id))

    # Reader user: SELECT only on the 6 Olist tables, read-only + timeout defaults.
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db_id, reader_id))
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(reader_id))
    allowed_table_refs = sql.SQL(", ").join(
        sql.SQL("public.{}").format(sql.Identifier(table)) for table, _, _ in TABLES
    )
    cur.execute(sql.SQL("GRANT SELECT ON TABLE {} TO {}").format(allowed_table_refs, reader_id))
    cur.execute(
        sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(reader_id)
    )
    cur.execute(
        sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(
            reader_id, sql.Literal(f"{cfg.query_timeout_seconds}s")
        )
    )

    # Logger user: INSERT only into logs.query_logs (cannot read logs or Olist tables).
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db_id, logger_id))
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA logs TO {}").format(logger_id))
    cur.execute(sql.SQL("GRANT INSERT ON TABLE logs.query_logs TO {}").format(logger_id))
    cur.execute(
        sql.SQL("GRANT USAGE ON SEQUENCE logs.query_logs_id_seq TO {}").format(logger_id)
    )

    print(
        f"[done] permissions set: '{cfg.reader_user}' (SELECT only) "
        f"and '{cfg.logger_user}' (INSERT logs only)"
    )


def load_csvs(conn: psycopg.Connection, cur: psycopg.Cursor, data_dir: Path) -> None:
    """Load the 6 Olist CSVs into empty tables using COPY."""
    for table, filename, columns in TABLES:
        cur.execute(
            sql.SQL("SELECT COUNT(*) FROM public.{}").format(sql.Identifier(table))
        )
        existing = cur.fetchone()[0]
        if existing > 0:
            print(f"[skip] {table} already has {existing:,} rows")
            continue

        csv_path = data_dir / filename
        if not csv_path.exists():
            raise FileNotFoundError(
                f"Missing required CSV file: {csv_path}. "
                "Place the Olist Kaggle CSVs in the data/ folder."
            )

        col_ids = sql.SQL(", ").join(sql.Identifier(c) for c in columns)
        copy_query = sql.SQL(
            "COPY public.{} ({}) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '')"
        ).format(sql.Identifier(table), col_ids)

        print(f"[load] {table} <- {filename} ...")
        with cur.copy(copy_query) as copy:
            with open(csv_path, "rb") as fh:
                first_chunk = True
                while chunk := fh.read(65536):
                    # Strip UTF-8 BOM if present at start of file
                    if first_chunk and chunk.startswith(b"\xef\xbb\xbf"):
                        chunk = chunk[3:]
                    first_chunk = False
                    copy.write(chunk)
        conn.commit()

        cur.execute(
            sql.SQL("SELECT COUNT(*) FROM public.{}").format(sql.Identifier(table))
        )
        loaded = cur.fetchone()[0]
        print(f"[done] {table}: {loaded:,} rows loaded")


def setup_database(cfg: SetupConfig) -> None:
    ensure_database(cfg)

    target_dsn = _dsn(cfg.host, cfg.port, cfg.target_db, cfg.admin_user, cfg.admin_password)
    with psycopg.connect(target_dsn) as conn:
        with conn.cursor() as cur:
            ensure_schema(cur)
            ensure_roles(cur, cfg)
            conn.commit()
            load_csvs(conn, cur, cfg.data_dir)


def main() -> None:
    cfg = load_config()
    setup_database(cfg)
    print("\nDatabase setup complete.")


if __name__ == "__main__":
    main()
