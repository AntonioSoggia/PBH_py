"""
db.py
─────
Database engine, schema discovery, insert helpers, diagnostics.
All SQL lives here — nothing else touches the DB directly.
"""

import logging
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from normalizer import normalize_record

load_dotenv()
logger = logging.getLogger(__name__)

engine = create_engine(
    os.getenv("MYSQL_URL_PROD"),
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    echo=False,
)


TARGET_TABLES = [
    "tb_products",
    "tb_product_nutriments",
    "tb_product_images",
    "tb_product_ingredients",
    "tb_product_languages",
    "tb_product_contributors",
]



def load_schema(conn, table_name: str) -> dict:
    """
    Query information_schema and return a dict:
        { column_name: { data_type, column_type, ... } }
    Keys are normalised to lowercase so MySQL's casing never matters.
    """
    result = conn.execute(
        text("""
            SELECT
                column_name,
                data_type,
                column_type,
                character_maximum_length,
                numeric_precision,
                numeric_scale,
                is_nullable,
                column_default,
                ordinal_position
            FROM information_schema.columns
            WHERE table_schema = DATABASE()
              AND table_name   = :table_name
            ORDER BY ordinal_position
        """),
        {"table_name": table_name},
    )

    # Normalise server-side column-name casing (MySQL can return UPPER or lower)
    keys = [k.lower() for k in result.keys()]
    schema = {}
    for row in result.fetchall():
        row_dict = dict(zip(keys, row))
        schema[row_dict["column_name"]] = row_dict

    return schema


def load_all_schemas(conn, tables: list) -> dict:
    """Load and return schemas for every table in *tables*."""
    return {t: load_schema(conn, t) for t in tables}


# ── Insert helpers ────────────────────────────────────────────────────────────

def _build_insert_sql(table_name: str, columns: list):
    cols_sql    = ", ".join(f"`{c}`" for c in columns)
    params_sql  = ", ".join(f":{c}"  for c in columns)
    return text(f"INSERT INTO `{table_name}` ({cols_sql}) VALUES ({params_sql})")


def insert_records(
    conn, table_name: str, records: list, schema: dict
) -> tuple[int, int]:
    """
    Normalize and bulk-insert *records* into *table_name*.

    Falls back to row-by-row on batch failure so one bad row
    never blocks the rest. Returns (ok_count, fail_count).
    """
    if not records:
        return 0, 0

    normalized = [
        normalize_record(r, schema, r.get("code") or r.get("id_public_product", "?"))
        for r in records
    ]

    columns = [c for c in normalized[0] if c in schema]
    sql     = _build_insert_sql(table_name, columns)

    # ── Attempt batch insert ──────────────────────────────────────────────────
    try:
        conn.execute(sql, normalized)
        return len(normalized), 0
    except Exception as err:
        logger.warning(
            f"⚠️  Batch insert failed for `{table_name}` "
            f"({len(normalized)} rows) → row-by-row fallback. {err}"
        )

    # ── Row-by-row fallback ───────────────────────────────────────────────────
    ok = fail = 0
    for row in normalized:
        row_id = row.get("code") or row.get("id_public_product", "?")
        try:
            conn.execute(sql, [row])
            ok += 1
        except Exception as row_err:
            fail += 1
            logger.error(f"❌ `{table_name}` [{row_id}] failed: {row_err}")

    return ok, fail


# ── Diagnostics ───────────────────────────────────────────────────────────────

def test_connection() -> bool:
    try:
        with engine.connect() as conn:
            count = conn.execute(
                text("SELECT COUNT(*) FROM tb_products")
            ).scalar()
            logger.info(f"✅ Connected — tb_products has {count:,} rows.")
            return True
    except Exception as exc:
        logger.error(f"❌ Connection failed: {exc}")
        return False


def show_table_counts(conn, tables: list) -> None:
    print("\n" + "=" * 55)
    print("📊 TABLE COUNTS")
    print("=" * 55)
    for table in tables:
        try:
            n = conn.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar()
            print(f"  {table:<45} {n:>10,}")
        except Exception as exc:
            print(f"  {table:<45} ERROR: {exc}")
    print("=" * 55 + "\n")