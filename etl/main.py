"""
main.py
───────
Entry point for the PBH ETL pipeline.

Usage
-----
    python main.py            # import 1 000 products (default)
    python main.py 50000      # import 50 000 products
"""

import gzip
import json
import logging
import sys
import uuid
from datetime import datetime

import requests

from db import (
    TARGET_TABLES,
    engine,
    insert_records,
    load_all_schemas,
    show_table_counts,
    test_connection,
)
from mappers import (
    map_contributors,
    map_images,
    map_ingredients,
    map_languages,
    map_nutriments,
    map_product,
)
from sqlalchemy import text

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────
OFF_URL    = "https://world.openfoodfacts.org/data/openfoodfacts-products.jsonl.gz"
HEADERS    = {"User-Agent": "PBH-ETL/1.0 (ichthys.group)"}
BATCH_SIZE = 200
CREATOR    = "PYTHON_ETL"


# ── Batch processor ───────────────────────────────────────────────────────────

def process_batch(batch: list, schemas: dict) -> tuple[int, int]:
    """
    Deduplicate, map, and insert one batch of OFF products.
    Returns (inserted_count, failed_count).
    """
    now   = datetime.utcnow()
    codes = [str(p.get("code", "")).strip()[:30] for p in batch if p.get("code")]
    if not codes:
        return 0, 0

    total_ok = total_fail = 0

    with engine.begin() as conn:

        # ── Skip codes already in the DB ──────────────────────────────────────
        existing = conn.execute(
            text("SELECT code FROM tb_products WHERE code IN :codes"),
            {"codes": tuple(codes) if len(codes) > 1 else (codes[0],)},
        ).fetchall()
        existing_codes = {row[0] for row in existing}

        # ── Build tb_products rows ────────────────────────────────────────────
        products_raw: list[dict] = []
        id_map: dict[str, str]   = {}   # code → uuid

        for p in batch:
            code = str(p.get("code", "")).strip()[:30]
            if not code or code in existing_codes:
                continue
            pub_id        = str(uuid.uuid4())
            id_map[code]  = pub_id
            products_raw.append(map_product(p, pub_id, now, CREATOR))

        if not products_raw:
            return 0, 0

        # ── INSERT tb_products ────────────────────────────────────────────────
        ok, fail  = insert_records(conn, "tb_products", products_raw, schemas["tb_products"])
        total_ok  += ok
        total_fail += fail

        # ── Retrieve auto-increment IDs ───────────────────────────────────────
        inserted_codes = list(id_map.keys())
        rows = conn.execute(
            text(
                "SELECT id, code, id_public_product "
                "FROM tb_products WHERE code IN :codes"
            ),
            {"codes": tuple(inserted_codes) if len(inserted_codes) > 1
                      else (inserted_codes[0],)},
        ).fetchall()
        db_id_map: dict[str, tuple[int, str]] = {
            row[1]: (row[0], row[2]) for row in rows
        }

        # ── Build child-table rows ────────────────────────────────────────────
        nutriments:   list = []
        images:       list = []
        ingredients:  list = []
        languages:    list = []
        contributors: list = []

        for p in batch:
            code = str(p.get("code", "")).strip()[:30]
            if code not in db_id_map:
                continue
            db_id, pub_id = db_id_map[code]

            nutriments  .append(map_nutriments  (p, db_id, pub_id, now, CREATOR))
            images      .extend(map_images       (p, db_id, pub_id, now, CREATOR))
            ingredients .extend(map_ingredients  (p, db_id, pub_id, now, CREATOR))
            languages   .extend(map_languages    (p, db_id, pub_id, now, CREATOR))
            contributors.extend(map_contributors (p, db_id, pub_id, now, CREATOR))

        # ── INSERT child tables ───────────────────────────────────────────────
        child_tables = {
            "tb_product_nutriments":   nutriments,
            "tb_product_images":       images,
            "tb_product_ingredients":  ingredients,
            "tb_product_languages":    languages,
            "tb_product_contributors": contributors,
        }
        for table_name, records in child_tables.items():
            if records and table_name in schemas:
                _, fail    = insert_records(conn, table_name, records, schemas[table_name])
                total_fail += fail

    return total_ok, total_fail


# ── Main ETL ──────────────────────────────────────────────────────────────────

def sync_data(limit: int = 1_000) -> None:
    logger.info("=" * 60)
    logger.info("🚀 PBH ETL Pipeline Starting…")
    logger.info("=" * 60)

    if not test_connection():
        return

    # Load every schema once — zero hardcoding
    logger.info("📐 Loading database schemas…")
    with engine.connect() as conn:
        schemas = load_all_schemas(conn, TARGET_TABLES)
        show_table_counts(conn, TARGET_TABLES)

    for table, schema in schemas.items():
        logger.info(f"  ✅ {table}: {len(schema)} columns")

    # Stream the OFF JSONL dump
    logger.info(f"📥 Downloading OFF data (limit: {limit:,})…")
    try:
        response = requests.get(OFF_URL, stream=True, headers=HEADERS, timeout=60)
        response.raise_for_status()
    except Exception as exc:
        logger.error(f"❌ Download failed: {exc}")
        return

    batch:      list = []
    count       = 0
    skipped     = 0
    total_ok    = 0
    total_fail  = 0

    with gzip.open(response.raw, "rt", encoding="utf-8") as f:
        for line in f:
            if count >= limit:
                break

            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue

            code = str(data.get("code", "")).strip()
            name = str(data.get("product_name", "")).strip()
            if not code or not name:
                skipped += 1
                continue

            batch.append(data)
            count += 1

            if len(batch) >= BATCH_SIZE:
                ok, fail    = process_batch(batch, schemas)
                total_ok   += ok
                total_fail += fail
                logger.info(
                    f"✅ {count:,} processed | "
                    f"inserted: {total_ok:,} | "
                    f"failed: {total_fail:,}"
                )
                batch = []

    # Final partial batch
    if batch:
        ok, fail    = process_batch(batch, schemas)
        total_ok   += ok
        total_fail += fail

    with engine.connect() as conn:
        show_table_counts(conn, TARGET_TABLES)

    logger.info("=" * 60)
    logger.info("🎉 ETL COMPLETE!")
    logger.info("=" * 60)
    logger.info(f"  ✅ Inserted : {total_ok:,}")
    logger.info(f"  ⏭️  Skipped  : {skipped:,}")
    logger.info(f"  ❌ Failed   : {total_fail:,}")
    logger.info("=" * 60)


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000
    sync_data(limit)