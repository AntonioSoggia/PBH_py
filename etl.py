import gzip
import json
import logging
import requests
import uuid
from datetime import datetime
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
import os

load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

MYSQL_URL = os.getenv("MYSQL_URL")
engine = create_engine(
    MYSQL_URL,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    echo=False
)

# ─────────────────────────────────────────────────────────────
# SCHEMA READER
# Reads the real MySQL schema at runtime - no hardcoding
# ─────────────────────────────────────────────────────────────
def load_schema(conn, table_name: str) -> dict:
    result = conn.execute(text("""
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
    """), {"table_name": table_name})

    # Get column keys from the cursor description, normalized to lowercase
    keys = [col.lower() for col in result.keys()]

    schema = {}
    for row in result.fetchall():
        row_dict = dict(zip(keys, row))          # zip normalized keys → values
        col_name = row_dict["column_name"]
        schema[col_name] = row_dict

    return schema


def load_all_schemas(conn, tables: list) -> dict:
    """Load schemas for all tables at once"""
    return {table: load_schema(conn, table) for table in tables}


# ─────────────────────────────────────────────────────────────
# TYPE-SAFE VALUE NORMALIZER
# Uses real column metadata - no hardcoded ranges
# ─────────────────────────────────────────────────────────────

# Integer ranges derived from MySQL standard
_SIGNED_RANGES = {
    "tinyint":   (-128,                  127),
    "smallint":  (-32_768,               32_767),
    "mediumint": (-8_388_608,            8_388_607),
    "int":       (-2_147_483_648,        2_147_483_647),
    "bigint":    (-9_223_372_036_854_775_808, 9_223_372_036_854_775_807),
}

_UNSIGNED_RANGES = {
    "tinyint":   (0,          255),
    "smallint":  (0,          65_535),
    "mediumint": (0,          16_777_215),
    "int":       (0,          4_294_967_295),
    "bigint":    (0,          18_446_744_073_709_551_615),
}


def normalize_value(column_name: str, value, col_meta: dict, row_id: str = "?"):
    """
    Normalize a value according to the real MySQL column definition.
    Raises ValueError with a clear message if the value cannot be stored.
    Returns None if the value is empty/null and the column allows null.
    """
    if value is None:
        return None

    data_type   = (col_meta.get("data_type")   or "").lower().strip()
    column_type = (col_meta.get("column_type")  or "").lower().strip()
    max_len     = col_meta.get("character_maximum_length")
    is_nullable = (col_meta.get("is_nullable")  or "YES").upper() == "YES"
    is_unsigned = "unsigned" in column_type

    # ── Normalize "null" strings from OFF ──────────────────
    if isinstance(value, str):
        stripped = value.strip()
        if stripped == "" or stripped.lower() == "null":
            return None
        value = stripped

    # ── JSON ───────────────────────────────────────────────
    if data_type == "json":
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, str):
            try:
                json.loads(value)   # validate
                return value
            except Exception:
                return None
        return None

    # ── String types ───────────────────────────────────────
    if data_type in {"varchar", "char", "tinytext", "text",
                     "mediumtext", "longtext", "enum", "set"}:
        s = str(value)
        if max_len is not None:
            s = s[:int(max_len)]
        return s

    # ── Integer types ──────────────────────────────────────
    if data_type in _SIGNED_RANGES:
        try:
            v = int(float(value))
        except (ValueError, TypeError):
            logger.debug(f"[{row_id}] {column_name}: cannot cast '{value}' to int → NULL")
            return None

        lo, hi = (_UNSIGNED_RANGES if is_unsigned else _SIGNED_RANGES)[data_type]

        if v < lo or v > hi:
            logger.warning(
                f"[{row_id}] {column_name}: value {v} out of range "
                f"[{lo}, {hi}] for {column_type} → NULL"
            )
            return None          # don't crash, just drop the bad value

        return v

    # ── Decimal / float / double ───────────────────────────
    if data_type in {"decimal", "numeric", "float", "double", "real"}:
        try:
            return float(value)
        except (ValueError, TypeError):
            return None

    # ── Date / datetime / timestamp ────────────────────────
    if data_type in {"date", "datetime", "timestamp"}:
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value))
        except Exception:
            return None

    # ── Fallback: return as-is ─────────────────────────────
    return value


def normalize_record(record: dict, schema: dict, row_id: str = "?") -> dict:
    """
    Normalize every field in a record against the real schema.
    Columns not present in the schema are silently dropped.
    """
    out = {}
    for col_name, value in record.items():
        if col_name not in schema:
            continue   # column doesn't exist in DB → skip
        out[col_name] = normalize_value(col_name, value, schema[col_name], row_id)
    return out


# ─────────────────────────────────────────────────────────────
# GENERIC INSERT WITH ROW-BY-ROW FALLBACK
# ─────────────────────────────────────────────────────────────

def build_insert_sql(table_name: str, columns: list) -> text:
    """Build a parameterized INSERT statement from column list"""
    backtick_cols = ", ".join(f"`{c}`" for c in columns)
    placeholders  = ", ".join(f":{c}" for c in columns)
    return text(f"INSERT INTO `{table_name}` ({backtick_cols}) VALUES ({placeholders})")


def insert_records(conn, table_name: str, records: list, schema: dict):
    """
    Insert records into a table.
    - Normalizes every value against the real schema.
    - Tries a batch first; on failure retries row by row.
    - Logs exactly which row failed and why.
    """
    if not records:
        return 0, 0

    # Normalize all records
    normalized = []
    for r in records:
        row_id = r.get("code") or r.get("id_public_product", "?")
        normalized.append(normalize_record(r, schema, row_id))

    # Use only columns that exist in the schema
    columns = [c for c in normalized[0].keys() if c in schema]
    sql = build_insert_sql(table_name, columns)

    try:
        conn.execute(sql, normalized)
        return len(normalized), 0
    except Exception as batch_err:
        logger.warning(
            f"⚠️  Batch insert failed for `{table_name}` "
            f"({len(normalized)} rows) → falling back to row-by-row. "
            f"Reason: {batch_err}"
        )

    ok = failed = 0
    for row in normalized:
        row_id = row.get("code") or row.get("id_public_product", "?")
        try:
            conn.execute(sql, [row])
            ok += 1
        except Exception as row_err:
            failed += 1
            logger.error(f"❌ `{table_name}` row [{row_id}] failed: {row_err}")

    return ok, failed


# ─────────────────────────────────────────────────────────────
# OFF → DB FIELD MAPPERS
# These functions read OpenFoodFacts JSON and return raw dicts.
# The normalizer + schema handle all type casting.
# ─────────────────────────────────────────────────────────────

def map_product(p: dict, public_id: str, now: datetime, creator: str) -> dict:
    return {
        "id_public_product":          public_id,
        "code":                       p.get("code"),
        "product_name":               p.get("product_name"),
        "product_name_fr":            p.get("product_name_fr"),
        "generic_name":               p.get("generic_name"),
        "generic_name_fr":            p.get("generic_name_fr"),
        "brands":                     p.get("brands"),
        "quantity":                   p.get("quantity"),
        "product_quantity":           p.get("product_quantity"),
        "product_quantity_unit":      p.get("product_quantity_unit"),
        "product_type":               p.get("product_type") or "food",
        "lang":                       p.get("lang"),
        "lc":                         p.get("lc"),
        "origins":                    p.get("origins"),
        "origins_tags":               p.get("origins_tags"),
        "manufacturing_places":       p.get("manufacturing_places"),
        "countries":                  p.get("countries"),
        "countries_tags":             p.get("countries_tags"),
        "purchase_places":            p.get("purchase_places"),
        "stores":                     p.get("stores"),
        "packaging":                  p.get("packaging"),
        "packaging_text":             p.get("packaging_text"),
        "packagings_complete":        p.get("packagings_complete"),
        "packagings_n":               p.get("packagings_n"),
        "labels":                     p.get("labels"),
        "categories":                 p.get("categories"),
        "allergens":                  p.get("allergens"),
        "allergens_from_ingredients": p.get("allergens_from_ingredients"),
        "traces":                     p.get("traces"),
        "nutriscore_grade":           p.get("nutriscore_grade"),
        "nutriscore_score":           p.get("nutriscore_score"),
        "nutriscore_score_opposite":  p.get("nutriscore_score_opposite"),
        "nutriscore_version":         p.get("nutriscore_version"),
        "ecoscore_grade":             p.get("ecoscore_grade"),
        "ecoscore_score":             p.get("ecoscore_score"),
        "nova_group":                 p.get("nova_group"),
        "fat_level":                  p.get("fat_level"),
        "saturated_fat_level":        p.get("saturated_fat_level"),
        "sugars_level":               p.get("sugars_level"),
        "salt_level":                 p.get("salt_level"),
        "ingredients_n":              p.get("ingredients_n"),
        "ingredients_lc":             p.get("ingredients_lc"),
        "ingredients_text":           p.get("ingredients_text"),
        "known_ingredients_n":        p.get("known_ingredients_n"),
        "unknown_ingredients_n":      p.get("unknown_ingredients_n"),
        "ingredients_percent_analysis": p.get("ingredients_percent_analysis"),
        "additives_n":                p.get("additives_n"),
        "pnns_groups_1":              p.get("pnns_groups_1"),
        "pnns_groups_2":              p.get("pnns_groups_2"),
        "food_groups":                p.get("food_groups"),
        "compared_to_category":       p.get("compared_to_category"),
        "ciqual_food_name_en":        p.get("ciqual_food_name_tags", [None])[0] if p.get("ciqual_food_name_tags") else None,
        "nutrition_data_per":         p.get("nutrition_data_per"),
        "nutrition_score_beverage":   p.get("nutrition_score_beverage"),
        "complete":                   p.get("complete"),
        "completeness":               p.get("completeness"),
        "creator":                    p.get("creator"),
        "last_editor":                p.get("last_editor"),
        "last_modified_by":           p.get("last_modified_by"),
        "data_sources":               p.get("data_sources"),
        "created_t":                  p.get("created_t"),
        "last_modified_t":            p.get("last_modified_t"),
        "last_updated_t":             p.get("last_updated_t"),
        "last_image_t":               p.get("last_image_t"),
        "rev":                        p.get("rev"),
        "schema_version":             p.get("schema_version"),
        "scans_n":                    p.get("scans_n") or 0,
        "unique_scans_n":             p.get("unique_scans_n") or 0,
        "popularity_key":             p.get("popularity_key"),
        "popularity_tags":            p.get("popularity_tags"),
        "date_create":                now,
        "name_create":                creator,
    }


def map_nutriments(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> dict:
    nuts = p.get("nutriments", {})
    
    def get(*keys):
        for k in keys:
            v = nuts.get(k)
            if v is not None:
                try: return float(v)
                except: pass
        return None

    return {
        "id_public_product_nutriment":      str(uuid.uuid4()),
        "id_product":                        db_id,
        "id_public_product":                 public_id,
        "nutrition_data_per":                p.get("nutrition_data_per") or "100g",
        "energy_kj":                         get("energy-kj_100g", "energy_kj"),
        "energy_kcal":                       get("energy-kcal_100g", "energy_kcal"),
        "fat":                               get("fat_100g"),
        "saturated_fat":                     get("saturated-fat_100g"),
        "carbohydrates":                     get("carbohydrates_100g"),
        "sugars":                            get("sugars_100g"),
        "added_sugars":                      get("added-sugars_100g"),
        "fiber":                             get("fiber_100g"),
        "proteins":                          get("proteins_100g"),
        "salt":                              get("salt_100g"),
        "sodium":                            get("sodium_100g"),
        "fruits_vegetables_nuts_estimate":   get("fruits-vegetables-nuts-estimate_100g"),
        "fruits_vegetables_legumes_estimate":get("fruits-vegetables-legumes-estimate_100g"),
        "nova_group":                        get("nova-group"),
        "date_create":                       now,
        "name_create":                       creator,
    }


def map_images(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list:
    images_data = p.get("images", {})
    code = str(p.get("code", "")).strip()
    rows = []

    # ── Build the base URL path ────────────────────────────
    # OFF stores images at:
    # https://images.openfoodfacts.org/images/products/XXX/YYY/ZZZ/WWWW/{imgid}.{size}.jpg
    # The path is the code split into groups: 000/010/120/9159
    if len(code) > 8:
        code_path = "/".join([code[0:3], code[3:6], code[6:9], code[9:]])
    else:
        code_path = code

    base_url = f"https://images.openfoodfacts.org/images/products/{code_path}"

    # ── Process "selected" images (front, nutrition, ingredients, packaging) ──
    selected = images_data.get("selected", {})

    for image_type, lang_dict in selected.items():
        if not isinstance(lang_dict, dict):
            continue

        for lang_code, img_data in lang_dict.items():
            if not isinstance(img_data, dict):
                continue

            imgid = img_data.get("imgid")
            rev   = img_data.get("rev")
            sizes = img_data.get("sizes", {})

            if not imgid:
                continue

            # Build URLs for each available size
            url_display = f"{base_url}/{imgid}.400.jpg"  if sizes.get("400")  else None
            url_small   = f"{base_url}/{imgid}.200.jpg"  if sizes.get("200")  else None
            url_thumb   = f"{base_url}/{imgid}.100.jpg"  if sizes.get("100")  else None
            url_full    = f"{base_url}/{imgid}.full.jpg"  if sizes.get("full") else None

            # Skip if no usable URL at all
            if not (url_display or url_full):
                continue

            rows.append({
                "id_public_product_image": str(uuid.uuid4()),
                "id_product":              db_id,
                "id_public_product":       public_id,
                "imgid":                   str(imgid),
                "image_type":              image_type,       # front, nutrition, ingredients, packaging
                "url_display":             url_display or url_full,
                "url_small":               url_small,
                "url_thumb":               url_thumb,
                "is_selected":             1,
                "date_create":             now,
                "name_create":             creator,
            })

    # ── Process "uploaded" images (raw uploads, not selected) ──────
    uploaded = images_data.get("uploaded", {})

    # Track which imgids are already selected to avoid duplicates
    selected_imgids = {r["imgid"] for r in rows}

    for imgid, img_data in uploaded.items():
        if not isinstance(img_data, dict):
            continue
        if imgid in selected_imgids:
            continue  # already captured as a selected image

        sizes = img_data.get("sizes", {})

        url_display = f"{base_url}/{imgid}.400.jpg"  if sizes.get("400")  else None
        url_small   = f"{base_url}/{imgid}.200.jpg"  if sizes.get("200")  else None
        url_thumb   = f"{base_url}/{imgid}.100.jpg"  if sizes.get("100")  else None
        url_full    = f"{base_url}/{imgid}.full.jpg"  if sizes.get("full") else None

        if not (url_display or url_full):
            continue

        rows.append({
            "id_public_product_image": str(uuid.uuid4()),
            "id_product":              db_id,
            "id_public_product":       public_id,
            "imgid":                   str(imgid),
            "image_type":              "raw",              # not categorized
            "url_display":             url_display or url_full,
            "url_small":               url_small,
            "url_thumb":               url_thumb,
            "is_selected":             0,                  # uploaded but not selected
            "date_create":             now,
            "name_create":             creator,
        })

    return rows


def map_ingredients(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list:
    rows = []
    for rank, ing in enumerate(p.get("ingredients", []), start=1):
        rows.append({
            "id_public_product_ingredient": str(uuid.uuid4()),
            "id_product":                   db_id,
            "id_public_product":            public_id,
            "rank":                         rank,
            "ingredient_tag_id":            ing.get("id"),
            "text":                         ing.get("text"),
            "ciqual_food_code":             ing.get("ciqual_food_code"),
            "ciqual_proxy_food_code":       ing.get("ciqual_proxy_food_code"),
            "ecobalyse_code":               ing.get("ecobalyse_code"),
            "percent_estimate":             ing.get("percent_estimate"),
            "percent_min":                  ing.get("percent_min"),
            "percent_max":                  ing.get("percent_max"),
            "vegan":                        ing.get("vegan"),
            "vegetarian":                   ing.get("vegetarian"),
            "is_in_taxonomy":               1 if ing.get("is_in_taxonomy") else 0,
            "date_create":                  now,
            "name_create":                  creator,
        })
    return rows


def map_languages(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list:
    rows = []
    for lang_tag, field_count in p.get("languages", {}).items():
        rows.append({
            "id_public_product_language": str(uuid.uuid4()),
            "id_product":                  db_id,
            "id_public_product":           public_id,
            "language_tag":                lang_tag,
            "language_code":               lang_tag[:2] if lang_tag else None,
            "field_count":                 field_count,
            "date_create":                 now,
            "name_create":                 creator,
        })
    return rows


def map_contributors(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list:
    rows = []
    # Creator
    if p.get("creator"):
        rows.append({
            "id_public_product_contributor": str(uuid.uuid4()),
            "id_product":                    db_id,
            "id_public_product":             public_id,
            "username":                      p.get("creator"),
            "role":                          "creator",
            "date_create":                   now,
            "name_create":                   creator,
        })
    # Last editor
    if p.get("last_editor") and p.get("last_editor") != p.get("creator"):
        rows.append({
            "id_public_product_contributor": str(uuid.uuid4()),
            "id_product":                    db_id,
            "id_public_product":             public_id,
            "username":                      p.get("last_editor"),
            "role":                          "editor",
            "date_create":                   now,
            "name_create":                   creator,
        })
    return rows


# ─────────────────────────────────────────────────────────────
# DIAGNOSTIC HELPERS
# ─────────────────────────────────────────────────────────────

def test_connection() -> bool:
    try:
        with engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM tb_products")).scalar()
            logger.info(f"✅ Connected! tb_products has {count:,} rows.")
            return True
    except Exception as e:
        logger.error(f"❌ Connection failed: {e}")
        return False


def show_table_counts(conn, tables: list):
    print("\n" + "=" * 55)
    print("📊 TABLE COUNTS")
    print("=" * 55)
    for table in tables:
        try:
            count = conn.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar()
            print(f"  {table:<45} {count:>10,}")
        except Exception as e:
            print(f"  {table:<45} ERROR: {e}")
    print("=" * 55 + "\n")


# ─────────────────────────────────────────────────────────────
# BATCH PROCESSOR
# ─────────────────────────────────────────────────────────────

# Tables we write to - discovered at runtime
TARGET_TABLES = [
    "tb_products",
    "tb_product_nutriments",
    "tb_product_images",
    "tb_product_ingredients",
    "tb_product_languages",
    "tb_product_contributors",
]


def process_batch(batch: list, schemas: dict) -> tuple:
    now     = datetime.utcnow()
    creator = "PYTHON_ETL"

    codes = [str(p.get("code", "")).strip()[:30] for p in batch if p.get("code")]
    if not codes:
        return 0, 0

    total_ok = total_fail = 0

    with engine.begin() as conn:

        # ── Deduplicate against existing rows ──────────────
        existing = conn.execute(
            text("SELECT code FROM tb_products WHERE code IN :codes"),
            {"codes": tuple(codes) if len(codes) > 1 else (codes[0],)}
        ).fetchall()
        existing_codes = {row[0] for row in existing}

        # ── Build product rows ─────────────────────────────
        products_raw = []
        id_map = {}   # code → uuid

        for p in batch:
            code = str(p.get("code", "")).strip()[:30]
            if not code or code in existing_codes:
                continue
            pub_id = str(uuid.uuid4())
            id_map[code] = pub_id
            products_raw.append(map_product(p, pub_id, now, creator))

        if not products_raw:
            return 0, 0

        # ── INSERT tb_products ─────────────────────────────
        ok, fail = insert_records(conn, "tb_products", products_raw, schemas["tb_products"])
        total_ok   += ok
        total_fail += fail

        # ── Fetch auto-increment IDs ───────────────────────
        inserted_codes = list(id_map.keys())
        rows = conn.execute(
            text("SELECT id, code, id_public_product FROM tb_products WHERE code IN :codes"),
            {"codes": tuple(inserted_codes) if len(inserted_codes) > 1 else (inserted_codes[0],)}
        ).fetchall()
        db_id_map = {row[1]: (row[0], row[2]) for row in rows}

        # ── Build child rows ───────────────────────────────
        nutriments   = []
        images       = []
        ingredients  = []
        languages    = []
        contributors = []

        for p in batch:
            code = str(p.get("code", "")).strip()[:30]
            if code not in db_id_map:
                continue
            db_id, pub_id = db_id_map[code]

            nutriments.append(map_nutriments(p, db_id, pub_id, now, creator))
            images      .extend(map_images(p, db_id, pub_id, now, creator))
            ingredients .extend(map_ingredients(p, db_id, pub_id, now, creator))
            languages   .extend(map_languages(p, db_id, pub_id, now, creator))
            contributors.extend(map_contributors(p, db_id, pub_id, now, creator))

        # ── INSERT child tables ────────────────────────────
        child_data = {
            "tb_product_nutriments":   nutriments,
            "tb_product_images":       images,
            "tb_product_ingredients":  ingredients,
            "tb_product_languages":    languages,
            "tb_product_contributors": contributors,
        }

        for table_name, records in child_data.items():
            if records and table_name in schemas:
                ok, fail = insert_records(conn, table_name, records, schemas[table_name])
                total_fail += fail

    return total_ok, total_fail


# ─────────────────────────────────────────────────────────────
# MAIN ETL
# ─────────────────────────────────────────────────────────────

def sync_data(limit: int = 1000):
    logger.info("=" * 60)
    logger.info("🚀 PBH ETL Pipeline Starting...")
    logger.info("=" * 60)

    if not test_connection():
        return

    # Load ALL schemas ONCE at startup - no hardcoding
    logger.info("📐 Loading database schemas...")
    with engine.connect() as conn:
        schemas = load_all_schemas(conn, TARGET_TABLES)
        show_table_counts(conn, TARGET_TABLES)

    for table, schema in schemas.items():
        logger.info(f"  ✅ {table}: {len(schema)} columns loaded")

    url     = "https://world.openfoodfacts.org/data/openfoodfacts-products.jsonl.gz"
    headers = {"User-Agent": "PBH-ETL/1.0 (ichthys.group)"}

    logger.info(f"📥 Downloading OFF data (limit: {limit:,} products)...")

    try:
        response = requests.get(url, stream=True, headers=headers, timeout=60)
        response.raise_for_status()
    except Exception as e:
        logger.error(f"❌ Download failed: {e}")
        return

    batch      = []
    batch_size = 200
    count      = 0
    skipped    = 0
    total_ok   = 0
    total_fail = 0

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

            if len(batch) >= batch_size:
                ok, fail = process_batch(batch, schemas)
                total_ok   += ok
                total_fail += fail
                logger.info(
                    f"✅ {count:,} processed | "
                    f"inserted: {total_ok:,} | "
                    f"failed: {total_fail:,}"
                )
                batch = []

    if batch:
        ok, fail = process_batch(batch, schemas)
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


if __name__ == "__main__":
    import sys
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    sync_data(limit)