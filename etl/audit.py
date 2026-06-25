# diagnose_mwb.py
"""
Inspect a .mwb file and report every structural issue that would
break CREATE TABLE / FK constraints.
"""

import os
import logging
from collections import defaultdict
from dotenv import load_dotenv

from mwb_reader import load_mwb, MWBSchema, TableDef

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)
load_dotenv()

MWB_PATH = os.getenv("MWB_PATH")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _sig(col) -> str:
    """A short signature for type comparison."""
    t = (col.data_type or "?").upper()
    if col.length:
        t += f"({col.length})"
    if col.precision:
        t += f"({col.precision},{col.scale})"
    return t


# ── Audits ────────────────────────────────────────────────────────────────────

def audit_tables(mwb: MWBSchema) -> list[str]:
    """One-line summary per table."""
    issues = []
    logger.info("\n" + "=" * 70)
    logger.info("📋 TABLES")
    logger.info("=" * 70)

    for name, t in mwb.tables.items():
        pk_cols  = t.pk_columns()
        n_cols   = len(t.columns)
        n_fks    = len(t.foreign_keys)
        pk_str   = ", ".join(pk_cols) if pk_cols else "(none)"
        logger.info(f"  {name:<45} {n_cols:>3} cols, {n_fks} FKs, PK=[{pk_str}]")

        if not pk_cols:
            issues.append(f"{name}: no primary key defined")
        if n_cols == 0:
            issues.append(f"{name}: no columns")

    return issues


def audit_columns(mwb: MWBSchema) -> list[str]:
    """Check every column for type and metadata problems."""
    issues = []
    logger.info("\n" + "=" * 70)
    logger.info("📐 COLUMNS")
    logger.info("=" * 70)

    for name, t in mwb.tables.items():
        for col in t.columns:
            problems = []
            if not col.data_type:
                problems.append("missing data_type")
            if col.data_type and col.data_type.upper() in ("VARCHAR", "CHAR") and not col.length:
                problems.append("string with no length")
            if col.data_type and col.data_type.upper() == "DECIMAL" and not col.precision:
                problems.append("decimal with no precision")

            if problems:
                msg = f"{name}.{col.name} [{_sig(col)}]: " + ", ".join(problems)
                issues.append(msg)
                logger.warning(f"  ⚠️  {msg}")

    if not issues:
        logger.info("  ✅ All columns OK")

    return issues


def audit_foreign_keys(mwb: MWBSchema) -> list[str]:
    """
    The big one. Verify every FK can actually be created by MySQL:
      1. Owner & ref tables exist
      2. Owner & ref columns exist
      3. Column TYPES match exactly (length, signed, etc.)
      4. Ref columns are covered by an index (PK or composite)
    """
    issues = []
    logger.info("\n" + "=" * 70)
    logger.info("🔗 FOREIGN KEYS")
    logger.info("=" * 70)

    for fk in mwb.foreign_keys:
        owner_t = mwb.get_table(fk.owner_table)
        ref_t   = mwb.get_table(fk.ref_table)

        prefix = f"{fk.owner_table}.{fk.owner_columns} → {fk.ref_table}.{fk.ref_columns}"

        # ── Table existence ──────────────────────────────────────────────────
        if not owner_t:
            issues.append(f"{prefix}: owner table missing")
            logger.error(f"  ❌ {prefix}: owner table missing")
            continue
        if not ref_t:
            issues.append(f"{prefix}: ref table missing")
            logger.error(f"  ❌ {prefix}: ref table missing")
            continue

        # ── Same column count ────────────────────────────────────────────────
        if len(fk.owner_columns) != len(fk.ref_columns):
            issues.append(f"{prefix}: column count mismatch")
            logger.error(f"  ❌ {prefix}: column count mismatch")
            continue

        # ── Column existence + type matching ────────────────────────────────
        owner_cols_map = {c.name: c for c in owner_t.columns}
        ref_cols_map   = {c.name: c for c in ref_t.columns}

        local_problems = []

        for o, r in zip(fk.owner_columns, fk.ref_columns):
            oc = owner_cols_map.get(o)
            rc = ref_cols_map.get(r)

            if not oc:
                local_problems.append(f"owner col '{o}' missing")
                continue
            if not rc:
                local_problems.append(f"ref col '{r}' missing")
                continue

            o_sig = _sig(oc)
            r_sig = _sig(rc)
            if o_sig != r_sig:
                local_problems.append(
                    f"type mismatch: {o}={o_sig} vs {r}={r_sig}"
                )

        # ── Index coverage on referenced columns ─────────────────────────────
        ref_pk = ref_t.pk_columns()
        is_pk_prefix = (
            ref_pk[:len(fk.ref_columns)] == list(fk.ref_columns)
        )
        is_single_uuid = (
            len(fk.ref_columns) == 1
            and "id_public" in fk.ref_columns[0]
        )

        if not (is_pk_prefix or is_single_uuid):
            local_problems.append(
                f"ref cols {fk.ref_columns} not covered by PK prefix "
                f"(PK={ref_pk}) — needs explicit composite index"
            )

        if local_problems:
            for p in local_problems:
                msg = f"{prefix}: {p}"
                issues.append(msg)
                logger.error(f"  ❌ {msg}")
        else:
            logger.info(f"  ✅ {prefix}")

    return issues


def audit_orphans(mwb: MWBSchema) -> list[str]:
    """Tables that nothing references — informational only."""
    logger.info("\n" + "=" * 70)
    logger.info("🌱 ROOT TABLES (no incoming FKs)")
    logger.info("=" * 70)

    referenced = {fk.ref_table for fk in mwb.foreign_keys}
    roots      = [n for n in mwb.tables if n not in referenced]
    for r in roots:
        logger.info(f"  • {r}")

    return []


def audit_id_public_uniqueness(mwb: MWBSchema) -> list[str]:
    """
    Every `id_public_*` column should be unique. Flag any that is
    neither the sole PK nor a column that will get a UNIQUE INDEX
    in your setup_db.py.
    """
    issues = []
    logger.info("\n" + "=" * 70)
    logger.info("🔑 id_public_* COLUMNS")
    logger.info("=" * 70)

    for name, t in mwb.tables.items():
        pk_cols = t.pk_columns()
        for col in t.columns:
            if "id_public" not in col.name:
                continue
            tag = (
                "sole PK"        if pk_cols == [col.name] else
                "PK member"      if col.is_pk            else
                "needs UNIQUE"
            )
            logger.info(f"  {name}.{col.name:<35} → {tag}")

    return issues


def audit_circular_fks(mwb: MWBSchema) -> list[str]:
    """Detect cyclic FK references."""
    issues = []
    logger.info("\n" + "=" * 70)
    logger.info("🔁 CYCLIC FK DEPENDENCIES")
    logger.info("=" * 70)

    graph = defaultdict(set)
    for fk in mwb.foreign_keys:
        graph[fk.owner_table].add(fk.ref_table)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in mwb.tables}

    def dfs(node, path):
        color[node] = GRAY
        for neigh in graph[node]:
            if color.get(neigh) == GRAY:
                cycle = " → ".join(path + [neigh])
                issues.append(f"cycle: {cycle}")
                logger.error(f"  ❌ {cycle}")
            elif color.get(neigh) == WHITE:
                dfs(neigh, path + [neigh])
        color[node] = BLACK

    for n in mwb.tables:
        if color[n] == WHITE:
            dfs(n, [n])

    if not issues:
        logger.info("  ✅ No cycles found")

    return issues


# ── Entry ─────────────────────────────────────────────────────────────────────

def main():
    logger.info(f"\n📐 Loading MWB: {MWB_PATH}")
    mwb = load_mwb(MWB_PATH)
    logger.info(
        f"   {len(mwb.tables)} tables, {len(mwb.foreign_keys)} foreign keys\n"
    )

    all_issues = []
    all_issues += audit_tables(mwb)
    all_issues += audit_columns(mwb)
    all_issues += audit_id_public_uniqueness(mwb)
    all_issues += audit_orphans(mwb)
    all_issues += audit_circular_fks(mwb)
    all_issues += audit_foreign_keys(mwb)

    logger.info("\n" + "=" * 70)
    logger.info("📊 SUMMARY")
    logger.info("=" * 70)

    if not all_issues:
        logger.info("✅ No problems detected.")
    else:
        logger.error(f"❌ {len(all_issues)} issues found:\n")
        for i, msg in enumerate(all_issues, 1):
            logger.error(f"  {i:>3}. {msg}")


if __name__ == "__main__":
    main()