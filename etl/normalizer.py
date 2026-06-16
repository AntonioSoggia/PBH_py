"""
normalizer.py
─────────────
Type-safe value normalization against real MySQL column metadata.
No hardcoded column names — driven entirely by information_schema.
"""

import json
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

# ── Integer ranges from MySQL standard ────────────────────────────────────────
_SIGNED_RANGES = {
    "tinyint":   (-128,                       127),
    "smallint":  (-32_768,                    32_767),
    "mediumint": (-8_388_608,                 8_388_607),
    "int":       (-2_147_483_648,             2_147_483_647),
    "bigint":    (-9_223_372_036_854_775_808, 9_223_372_036_854_775_807),
}

_UNSIGNED_RANGES = {
    "tinyint":   (0,  255),
    "smallint":  (0,  65_535),
    "mediumint": (0,  16_777_215),
    "int":       (0,  4_294_967_295),
    "bigint":    (0,  18_446_744_073_709_551_615),
}

_STRING_TYPES = {
    "varchar", "char", "tinytext", "text",
    "mediumtext", "longtext", "enum", "set",
}

_FLOAT_TYPES = {"decimal", "numeric", "float", "double", "real"}

_DATE_TYPES  = {"date", "datetime", "timestamp"}


def normalize_value(column_name: str, value, col_meta: dict, row_id: str = "?"):
    """
    Cast *value* to the type declared in *col_meta* (from information_schema).

    Returns
    -------
    Correctly typed Python value, or None when the value cannot be stored.
    """
    if value is None:
        return None

    data_type   = (col_meta.get("data_type")  or "").lower().strip()
    column_type = (col_meta.get("column_type") or "").lower().strip()
    max_len     = col_meta.get("character_maximum_length")
    is_unsigned = "unsigned" in column_type

    # ── Treat empty / literal-"null" strings as NULL ──────────────────────────
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or stripped.lower() == "null":
            return None
        value = stripped

    # ── JSON ──────────────────────────────────────────────────────────────────
    if data_type == "json":
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, str):
            try:
                json.loads(value)   # validate — keep original string
                return value
            except Exception:
                return None
        return None

    # ── String types ──────────────────────────────────────────────────────────
    if data_type in _STRING_TYPES:
        s = str(value)
        if max_len is not None:
            s = s[:int(max_len)]
        return s

    # ── Integer types ─────────────────────────────────────────────────────────
    if data_type in _SIGNED_RANGES:
        try:
            v = int(float(value))
        except (ValueError, TypeError):
            logger.debug(
                f"[{row_id}] {column_name}: cannot cast '{value}' to int → NULL"
            )
            return None

        lo, hi = (_UNSIGNED_RANGES if is_unsigned else _SIGNED_RANGES)[data_type]
        if v < lo or v > hi:
            logger.warning(
                f"[{row_id}] {column_name}: value {v} out of range "
                f"[{lo}, {hi}] for {column_type} → NULL"
            )
            return None

        return v

    # ── Decimal / float / double ──────────────────────────────────────────────
    if data_type in _FLOAT_TYPES:
        try:
            return float(value)
        except (ValueError, TypeError):
            return None

    # ── Date / datetime / timestamp ───────────────────────────────────────────
    if data_type in _DATE_TYPES:
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value))
        except Exception:
            return None

    # ── Fallback ──────────────────────────────────────────────────────────────
    return value


def normalize_record(record: dict, schema: dict, row_id: str = "?") -> dict:
    """
    Normalize every field in *record* against *schema*.
    Columns absent from the schema are silently dropped.
    """
    return {
        col: normalize_value(col, val, schema[col], row_id)
        for col, val in record.items()
        if col in schema
    }