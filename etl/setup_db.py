# setup_db.py

import argparse
import logging
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from mwb_reader import load_mwb, MWBSchema, TableDef, ColumnDef

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
load_dotenv()

engine   = create_engine(os.getenv("MYSQL_URL"), pool_pre_ping=True, echo=False)
MWB_PATH = os.getenv("MWB_PATH")


# ── Type map ──────────────────────────────────────────────────────────────────

_TYPE_MAP = {
    "VARCHAR":    lambda col: f"VARCHAR({col.length or 255}) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci",
    "CHAR":       lambda col: f"CHAR({col.length or 1}) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci",
    "TEXT":       lambda _:   "TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci",
    "MEDIUMTEXT": lambda _:   "MEDIUMTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci",
    "LONGTEXT":   lambda _:   "LONGTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci",
    "TINYTEXT":   lambda _:   "TINYTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci",
    "INT":        lambda _:   "INT",
    "TINYINT":    lambda _:   "TINYINT",
    "SMALLINT":   lambda _:   "SMALLINT",
    "MEDIUMINT":  lambda _:   "MEDIUMINT",
    "BIGINT":     lambda _:   "BIGINT",
    "FLOAT":      lambda _:   "FLOAT",
    "DOUBLE":     lambda _:   "DOUBLE",
    "DECIMAL":    lambda col: f"DECIMAL({col.precision or 10},{col.scale or 2})",
    "BOOLEAN":    lambda _:   "TINYINT(1)",
    "BOOL":       lambda _:   "TINYINT(1)",
    "DATE":       lambda _:   "DATE",
    "DATETIME":   lambda _:   "DATETIME",
    "DATETIME_F": lambda _:   "DATETIME",
    "TIMESTAMP":  lambda _:   "TIMESTAMP",
    "JSON":       lambda _:   "JSON",
    "BLOB":       lambda _:   "BLOB",
    "MEDIUMBLOB": lambda _:   "MEDIUMBLOB",
    "LONGBLOB":   lambda _:   "LONGBLOB",
"ENUM": lambda col: (
    f"ENUM({col.length}) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    if col.length and str(col.length).strip() and not str(col.length).strip().startswith("-")
    else "VARCHAR(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
),}

_INT_TYPES = {"INT", "BIGINT", "MEDIUMINT", "SMALLINT"}


def _is_auto_pk(col: ColumnDef) -> bool:
    """The integer surrogate PK gets AUTO_INCREMENT."""
    return (
        col.is_pk
        and not col.is_fk
        and col.name == "id"
        and col.data_type.upper() in _INT_TYPES
    )


def _mysql_type(col: ColumnDef) -> str:
    raw    = (col.data_type or "VARCHAR").upper().strip()
    mapper = _TYPE_MAP.get(raw)
    if not mapper:
        logger.warning(f"  ⚠️  Unknown type '{raw}' for '{col.name}' — using TEXT")
        return "TEXT"

    base = mapper(col)
    # UNSIGNED on every integer PK or FK so child/parent types match exactly
    if raw in _INT_TYPES and (col.is_pk or col.is_fk):
        base += " UNSIGNED"
    return base


def _build_column_ddl(col: ColumnDef) -> str:
    parts = [f"  `{col.name}`", _mysql_type(col)]
    parts.append("NULL" if col.is_nullable else "NOT NULL")

    if col.default:
        default = col.default.strip().strip("'")
        upper   = default.upper()
        if upper in ("NULL", "CURRENT_TIMESTAMP", "TRUE", "FALSE"):
            parts.append(f"DEFAULT {upper}")
        else:
            parts.append(f"DEFAULT '{default}'")
    elif col.is_nullable:
        parts.append("DEFAULT NULL")

    if _is_auto_pk(col):
        parts.append("AUTO_INCREMENT")

    return " ".join(parts)


def _build_create_table_sql(table: TableDef, mwb: MWBSchema) -> str:
    """
    Build a complete CREATE TABLE statement.

    Indexes added automatically:
      1. UNIQUE INDEX for every id_public_* column not already the sole PK
      2. Composite INDEX in the exact order required by every incoming FK
         (MySQL requires referenced columns to be the leftmost prefix of an
         index, in the same column order as the FK clause — not the PK order)
    """
    lines = []

    # ── Columns ───────────────────────────────────────────────────────────────
    for col in table.columns:
        lines.append(_build_column_ddl(col))

    # ── Primary Key ───────────────────────────────────────────────────────────
    pk_cols = table.pk_columns()
    if pk_cols:
        pk_str = ", ".join(f"`{c}`" for c in pk_cols)
        lines.append(f"  PRIMARY KEY ({pk_str})")

    # ── UNIQUE indexes for id_public_* columns ────────────────────────────────
    # Skip if the column is the sole PK column (PK already gives uniqueness).
    for col in table.columns:
        if "id_public" not in col.name:
            continue
        if pk_cols == [col.name]:
            continue
        if col.is_fk:                  # <--- AJOUTE CETTE LIGNE !
            continue                   # <--- AJOUTE CETTE LIGNE !

        lines.append(f"  UNIQUE INDEX `uq_{col.name}` (`{col.name}`)")

    # ── Composite indexes for every incoming multi-column FK ──────────────────
    # MySQL requires the referenced columns to be covered by an index where
    # they form the leftmost prefix IN THE SAME ORDER as the FK clause.
    # A PK on (id, id_public_x) does NOT satisfy a FK referencing
    # (id_public_x, id) — different order, different index required.
    col_names_set = set(table.column_names())
    added_orders: set[tuple] = set()

    # The PK ordering counts as one "already-covered" prefix
    if pk_cols:
        added_orders.add(tuple(pk_cols))

    for fk in mwb.foreign_keys:
        if fk.ref_table != table.name:
            continue
        if len(fk.ref_columns) <= 1:
            continue                        # single-col FK — UNIQUE handles it

        order_tuple = tuple(fk.ref_columns)

        if order_tuple in added_orders:
            continue
        if not all(c in col_names_set for c in fk.ref_columns):
            continue

        # Already covered as the leftmost prefix of any added index?
        already_covered = any(
            tuple(existing[:len(order_tuple)]) == order_tuple
            for existing in added_orders
        )
        if already_covered:
            continue

        idx_name = "idx_" + "_".join(fk.ref_columns)
        idx_cols = ", ".join(f"`{c}`" for c in fk.ref_columns)
        lines.append(f"  INDEX `{idx_name}` ({idx_cols})")
        added_orders.add(order_tuple)

    # ── Foreign Keys ──────────────────────────────────────────────────────────
    for fk in table.foreign_keys:
        owner_cols = ", ".join(f"`{c}`" for c in fk.owner_columns)
        ref_cols   = ", ".join(f"`{c}`" for c in fk.ref_columns)
        lines.append(
            f"  CONSTRAINT `{fk.fk_name}` "
            f"FOREIGN KEY ({owner_cols}) "
            f"REFERENCES `{fk.ref_table}` ({ref_cols}) "
            f"ON DELETE {fk.on_delete} ON UPDATE {fk.on_update}"
        )

    body = ",\n".join(lines)
    return (
        f"CREATE TABLE IF NOT EXISTS `{table.name}` (\n"
        f"{body}\n"
        f") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;"
    )


# ── Drop / Create / Verify ────────────────────────────────────────────────────

def drop_all_tables(conn, mwb: MWBSchema) -> None:
    logger.info("🗑️  Dropping existing tables…")
    table_names = [t.name for t in mwb.tables.values()]
    reverse     = list(reversed(mwb.insert_order(table_names)))

    conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
    for name in reverse:
        try:
            conn.execute(text(f"DROP TABLE IF EXISTS `{name}`"))
            logger.info(f"  🗑️  Dropped: {name}")
        except Exception as exc:
            logger.error(f"  ❌ Could not drop {name}: {exc}")
    conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))

def create_all_tables(mwb: MWBSchema) -> None:
    logger.info("🏗️  Creating tables…")
    table_names = [t.name for t in mwb.tables.values()]
    order       = mwb.insert_order(table_names)

    for name in order:
        tbl = mwb.get_table(name)
        sql = _build_create_table_sql(tbl, mwb)
        logger.debug(f"\n{sql}\n")

        try:
            with engine.begin() as conn:        # ← own transaction per table
                conn.execute(text(sql))
            logger.info(
                f"  ✅ Created: {name:<45} "
                f"({len(tbl.columns)} cols, {len(tbl.foreign_keys)} FKs)"
            )
        except Exception as exc:
            logger.error(f"  ❌ Failed to create {name}: {exc}\n     SQL:\n{sql}")
            raise

def verify_structure(conn, mwb: MWBSchema) -> bool:
    logger.info("🔍 Verifying database structure…")
    all_ok = True

    for name, tbl in mwb.tables.items():
        exists = conn.execute(text("""
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = DATABASE() AND table_name = :t
        """), {"t": name}).scalar()

        if not exists:
            logger.error(f"  ❌ {name}: TABLE MISSING IN DB")
            all_ok = False
            continue

        db_cols = conn.execute(text("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name = :t
            ORDER BY ordinal_position
        """), {"t": name}).fetchall()

        db_col_names  = {row[0] for row in db_cols}
        mwb_col_names = set(tbl.column_names())
        missing       = mwb_col_names - db_col_names
        extra         = db_col_names  - mwb_col_names

        if not missing and not extra:
            logger.info(f"  ✅ {name:<45} {len(db_col_names)} columns — OK")
        else:
            all_ok = False
            if missing:
                logger.warning(f"  ⚠️  {name}: in MWB but NOT in DB: {missing}")
            if extra:
                logger.warning(f"  ⚠️  {name}: in DB but NOT in MWB: {extra}")

    return all_ok


# ── Entry point ───────────────────────────────────────────────────────────────

def setup(drop: bool = False, verify: bool = False) -> None:
    logger.info("=" * 60)
    logger.info("🏗️  PBH Database Setup")
    logger.info("=" * 60)

    logger.info(f"📐 Reading MWB schema from '{MWB_PATH}'…")
    mwb = load_mwb(MWB_PATH)
    logger.info(f"  ✅ {len(mwb.tables)} tables, {len(mwb.foreign_keys)} relationships")

    table_names = [t.name for t in mwb.tables.values()]
    order       = mwb.insert_order(table_names)
    logger.info(f"📋 Insert order: {' → '.join(order)}")

    # Each DDL runs in its own short-lived connection so MySQL fully commits
    # the metadata before the next table references it.
    if drop:
        with engine.begin() as conn:
            drop_all_tables(conn, mwb)

    create_all_tables(mwb)        # ← no shared conn — opens its own per table

    if verify:
        with engine.connect() as conn:
            ok = verify_structure(conn, mwb)
            if ok:
                logger.info("✅ Structure verified.")
            else:
                logger.warning("⚠️  Mismatches found — check warnings above.")

    logger.info("=" * 60)
    logger.info("🎉 Setup complete.")
    logger.info("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PBH Database Setup")
    parser.add_argument("--drop",   action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    setup(drop=args.drop, verify=args.verify)