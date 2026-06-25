# main.py
import os
import gzip
import json
import logging
import sys
import uuid
from datetime import datetime

import requests
from sqlalchemy import text
from dotenv import load_dotenv

from db import engine, insert_records, load_all_schemas, show_table_counts, test_connection
from mappers import CHILD_DATA_PRODUCERS
from mwb_reader import load_mwb

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

HEADERS    = {"User-Agent": "PBH-ETL/1.0 (ichthys.group)"}
BATCH_SIZE = 500
CREATOR    = "PYTHON_ETL"
MWB_PATH   = os.getenv("MWB_PATH")
OFF_URL    = os.getenv("OFF_URL")


# ── Row router ────────────────────────────────────────────────────────────────

def _match_rows_to_tables(flat_dicts: list[dict], child_tables: list) -> dict:
    """
    Route each flat dict to the child table whose columns it best satisfies.
    Pure column overlap scoring — no names, no assumptions.
    Returns { TableDef: [row, ...] }
    """
    result = {t: [] for t in child_tables}

    for row in flat_dicts:
        row_keys   = set(row.keys())
        best_table = None
        best_score = -1

        for table in child_tables:
            score = len(row_keys & set(table.column_names()))
            if score > best_score:
                best_score = score
                best_table = table

        if best_table and best_score > 0:
            result[best_table].append({
                col.name: row.get(col.name)
                for col in best_table.columns
            })

    return result


# ── Batch processor ───────────────────────────────────────────────────────────

def process_batch(
    batch:              list,
    schemas:            dict,
    mwb,
    parent_table,            # TableDef
    child_tables:       list, # [TableDef, ...] in FK-safe order
) -> tuple[int, int]:

    now        = datetime.utcnow()
    total_ok   = 0
    total_fail = 0

    codes = [str(p.get("code", "")).strip()[:30] for p in batch if p.get("code")]
    if not codes:
        return 0, 0

    with engine.begin() as conn:

        # ── Deduplicate ───────────────────────────────────────────────────────
        existing = conn.execute(
            text(f"SELECT code FROM `{parent_table.name}` WHERE code IN :codes"),
            {"codes": tuple(codes) if len(codes) > 1 else (codes[0],)},
        ).fetchall()
        existing_codes = {row[0] for row in existing}

        # ── Build parent rows from MWB columns only ───────────────────────────
        products_raw = []
        id_map       = {}   # code → pub_id

        for p in batch:
            code = str(p.get("code", "")).strip()[:30]
            if not code or code in existing_codes:
                continue
            pub_id       = str(uuid.uuid4())
            id_map[code] = pub_id
            products_raw.append({
                col.name: (
                    None    if col.name == "id" else                # <--- AJOUTE CETTE LIGNE
                    pub_id  if col.name == "id_public_product" else
                    now     if col.name == "date_create"       else
                    CREATOR if col.name == "name_create"       else
                    p.get(col.name)
                )
                for col in parent_table.columns
            })

        if not products_raw:
            return 0, 0

        # ── Insert parent ─────────────────────────────────────────────────────
        ok, fail    = insert_records(conn, parent_table.name, products_raw, schemas[parent_table.name])
        total_ok   += ok
        total_fail += fail

        if ok == 0:
            return total_ok, total_fail

        # ── Fetch generated DB IDs ────────────────────────────────────────────
        inserted_codes = list(id_map.keys())
        rows = conn.execute(
            text(f"SELECT id, code, id_public_product FROM `{parent_table.name}` WHERE code IN :codes"),
            {"codes": tuple(inserted_codes) if len(inserted_codes) > 1 else (inserted_codes[0],)},
        ).fetchall()
        db_id_map = {row[1]: (row[0], row[2]) for row in rows}

        # ── Collect all flat dicts from all producers ─────────────────────────
        all_flat: list[dict] = []
        for p in batch:
            code = str(p.get("code", "")).strip()[:30]
            if code not in db_id_map:
                continue
            db_id, pub_id = db_id_map[code]
            for producer in CHILD_DATA_PRODUCERS:
                all_flat.extend(producer(p, db_id, pub_id, now, CREATOR))

        # ── Route flat dicts to tables, insert in FK-safe order ───────────────
        matched = _match_rows_to_tables(all_flat, child_tables)

        for table in child_tables:
            records = matched.get(table, [])
            if not records or table.name not in schemas:
                continue
            _, fail     = insert_records(conn, table.name, records, schemas[table.name])
            total_fail += fail

    return total_ok, total_fail


# ── Main ETL ──────────────────────────────────────────────────────────────────

def sync_data(limit: int = 1_000) -> None:
    logger.info("=" * 60)
    logger.info("🚀 PBH ETL Pipeline Starting…")
    logger.info("=" * 60)

    if not test_connection():
        logger.error("❌ Cannot connect to database. Aborting.")
        return

    # ── Load MWB ──────────────────────────────────────────────────────────────
    logger.info(f"📐 Loading MWB schema from '{MWB_PATH}'…")
    try:
        mwb = load_mwb(MWB_PATH)
        logger.info(f"  ✅ {len(mwb.tables)} tables, {len(mwb.foreign_keys)} relationships")
    except FileNotFoundError:
        logger.error(f"❌ MWB not found at '{MWB_PATH}'. Aborting.")
        return

    # ── Derive everything from the MWB ────────────────────────────────────────
    all_tables  = list(mwb.tables.values())
    name_order  = mwb.insert_order([t.name for t in all_tables])

    # ── In sync_data(), replace the root-finding block with: ──────────────────

    PARENT_TABLE_NAME = "tb_products"   # ← the table OFF products land in

    parent_table = mwb.get_table(PARENT_TABLE_NAME)
    if not parent_table:
        logger.error(f"❌ Parent table '{PARENT_TABLE_NAME}' not in MWB.")
        return

# Children = every table that has any FK pointing to the parent,
# directly or transitively. For OFF data we only care about direct children.
    child_names = {
        fk.owner_table for fk in mwb.foreign_keys
        if fk.ref_table == PARENT_TABLE_NAME
    }
    
    # FK-safe order, restricted to parent + direct children
    relevant = [PARENT_TABLE_NAME] + sorted(child_names)
    name_order = mwb.insert_order(relevant)
    child_tables = [
        mwb.get_table(n) for n in name_order if n != PARENT_TABLE_NAME
    ]
    table_names = [t.name for t in [parent_table] + child_tables]
    
    logger.info(f"  Parent   : {parent_table.name}")
    logger.info(f"  Children : {' → '.join(t.name for t in child_tables)}")

    # ── Load live DB schemas ───────────────────────────────────────────────────
    logger.info("📐 Loading live DB schemas…")
    with engine.connect() as conn:
        schemas = load_all_schemas(conn, table_names)
        show_table_counts(conn, table_names)

    for t, schema in schemas.items():
        logger.info(f"  ✅ {t}: {len(schema)} columns")

    # ── Stream OFF data ────────────────────────────────────────────────────────
    logger.info(f"📥 Downloading OFF data (limit: {limit:,})…")
    try:
        response = requests.get(OFF_URL, stream=True, headers=HEADERS, timeout=(10, 300))
        response.raise_for_status()
    except Exception as exc:
        logger.error(f"❌ Download failed: {exc}")
        return

    batch      = []
    count      = 0
    skipped    = 0
    total_ok   = 0
    total_fail = 0

    try:
        with gzip.open(response.raw, "rt", encoding="utf-8") as f:
            for line in f:
                if count >= limit:
                    break

                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    skipped += 1
                    continue

                if not str(data.get("code", "")).strip() or not str(data.get("product_name", "")).strip():
                    skipped += 1
                    continue

                batch.append(data)
                count += 1

                if len(batch) >= BATCH_SIZE:
                    ok, fail    = process_batch(batch, schemas, mwb, parent_table, child_tables)
                    total_ok   += ok
                    total_fail += fail
                    logger.info(f"✅ {count:,} processed | inserted: {total_ok:,} | failed: {total_fail:,}")
                    batch = []

        if batch:
            ok, fail    = process_batch(batch, schemas, mwb, parent_table, child_tables)
            total_ok   += ok
            total_fail += fail

    except KeyboardInterrupt:
        logger.warning(f"⚠️  Interrupted. Processed: {count:,} | Inserted: {total_ok:,}")

    except Exception as exc:
        logger.error(f"❌ Unexpected error: {exc}", exc_info=True)

    finally:
        response.close()
        logger.info("🔌 HTTP stream closed.")
        try:
            with engine.connect() as conn:
                show_table_counts(conn, table_names)
        except Exception:
            pass

        logger.info("=" * 60)
        logger.info(f"  ✅ Inserted : {total_ok:,}")
        logger.info(f"  ⏭️  Skipped  : {skipped:,}")
        logger.info(f"  ❌ Failed   : {total_fail:,}")
        logger.info("=" * 60)


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000
    sync_data(limit)