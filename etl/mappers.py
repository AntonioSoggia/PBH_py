"""
mappers.py
──────────
Pure functions: OFF product JSON  →  raw Python dicts ready for DB insert.
No DB access, no normalization — that happens in db.py / normalizer.py.
"""

import uuid
from datetime import datetime


# ── Helpers ───────────────────────────────────────────────────────────────────

def _off_image_base_url(code: str) -> str:
    """
    Build the OFF CDN base URL for a product's images.
    Codes longer than 8 digits are split into 3-digit groups:
      0000101209159  →  000/010/120/9159
    """
    code = code.strip()
    if len(code) > 8:
        path = "/".join([code[0:3], code[3:6], code[6:9], code[9:]])
    else:
        path = code
    return f"https://images.openfoodfacts.org/images/products/{path}"


def _nutriment_getter(nuts: dict):
    """Return a helper that tries multiple keys and casts to float."""
    def get(*keys):
        for k in keys:
            v = nuts.get(k)
            if v is not None:
                try:
                    return float(v)
                except (ValueError, TypeError):
                    pass
        return None
    return get


# ── Public mappers ────────────────────────────────────────────────────────────

def map_product(p: dict, public_id: str, now: datetime, creator: str) -> dict:
    return {
        "id_public_product":             public_id,
        "code":                          p.get("code"),
        "product_name":                  p.get("product_name"),
        "product_name_fr":               p.get("product_name_fr"),
        "generic_name":                  p.get("generic_name"),
        "generic_name_fr":               p.get("generic_name_fr"),
        "brands":                        p.get("brands"),
        "quantity":                      p.get("quantity"),
        "product_quantity":              p.get("product_quantity"),
        "product_quantity_unit":         p.get("product_quantity_unit"),
        "product_type":                  p.get("product_type") or "food",
        "lang":                          p.get("lang"),
        "lc":                            p.get("lc"),
        "origins":                       p.get("origins"),
        "origins_tags":                  p.get("origins_tags"),
        "manufacturing_places":          p.get("manufacturing_places"),
        "countries":                     p.get("countries"),
        "countries_tags":                p.get("countries_tags"),
        "purchase_places":               p.get("purchase_places"),
        "stores":                        p.get("stores"),
        "packaging":                     p.get("packaging"),
        "packaging_text":                p.get("packaging_text"),
        "packagings_complete":           p.get("packagings_complete"),
        "packagings_n":                  p.get("packagings_n"),
        "labels":                        p.get("labels"),
        "categories":                    p.get("categories"),
        "allergens":                     p.get("allergens"),
        "allergens_from_ingredients":    p.get("allergens_from_ingredients"),
        "traces":                        p.get("traces"),
        "nutriscore_grade":              p.get("nutriscore_grade"),
        "nutriscore_score":              p.get("nutriscore_score"),
        "nutriscore_score_opposite":     p.get("nutriscore_score_opposite"),
        "nutriscore_version":            p.get("nutriscore_version"),
        "ecoscore_grade":                p.get("ecoscore_grade"),
        "ecoscore_score":                p.get("ecoscore_score"),
        "nova_group":                    p.get("nova_group"),
        "fat_level":                     p.get("fat_level"),
        "saturated_fat_level":           p.get("saturated_fat_level"),
        "sugars_level":                  p.get("sugars_level"),
        "salt_level":                    p.get("salt_level"),
        "ingredients_n":                 p.get("ingredients_n"),
        "ingredients_lc":                p.get("ingredients_lc"),
        "ingredients_text":              p.get("ingredients_text"),
        "known_ingredients_n":           p.get("known_ingredients_n"),
        "unknown_ingredients_n":         p.get("unknown_ingredients_n"),
        "ingredients_percent_analysis":  p.get("ingredients_percent_analysis"),
        "additives_n":                   p.get("additives_n"),
        "pnns_groups_1":                 p.get("pnns_groups_1"),
        "pnns_groups_2":                 p.get("pnns_groups_2"),
        "food_groups":                   p.get("food_groups"),
        "compared_to_category":          p.get("compared_to_category"),
        "ciqual_food_name_en":           (p.get("ciqual_food_name_tags") or [None])[0],
        "nutrition_data_per":            p.get("nutrition_data_per"),
        "nutrition_score_beverage":      p.get("nutrition_score_beverage"),
        "complete":                      p.get("complete"),
        "completeness":                  p.get("completeness"),
        "creator":                       p.get("creator"),
        "last_editor":                   p.get("last_editor"),
        "last_modified_by":              p.get("last_modified_by"),
        "data_sources":                  p.get("data_sources"),
        "created_t":                     p.get("created_t"),
        "last_modified_t":               p.get("last_modified_t"),
        "last_updated_t":                p.get("last_updated_t"),
        "last_image_t":                  p.get("last_image_t"),
        "rev":                           p.get("rev"),
        "schema_version":                p.get("schema_version"),
        "scans_n":                       p.get("scans_n") or 0,
        "unique_scans_n":                p.get("unique_scans_n") or 0,
        "popularity_key":                p.get("popularity_key"),
        "popularity_tags":               p.get("popularity_tags"),
        "date_create":                   now,
        "name_create":                   creator,
    }


def map_nutriments(
    p: dict, db_id: int, public_id: str, now: datetime, creator: str
) -> dict:
    get = _nutriment_getter(p.get("nutriments") or {})
    return {
        "id_public_product_nutriment":       str(uuid.uuid4()),
        "id_product":                         db_id,
        "id_public_product":                  public_id,
        "nutrition_data_per":                 p.get("nutrition_data_per") or "100g",
        "energy_kj":                          get("energy-kj_100g",  "energy_kj"),
        "energy_kcal":                        get("energy-kcal_100g","energy_kcal"),
        "fat":                                get("fat_100g"),
        "saturated_fat":                      get("saturated-fat_100g"),
        "carbohydrates":                      get("carbohydrates_100g"),
        "sugars":                             get("sugars_100g"),
        "added_sugars":                       get("added-sugars_100g"),
        "fiber":                              get("fiber_100g"),
        "proteins":                           get("proteins_100g"),
        "salt":                               get("salt_100g"),
        "sodium":                             get("sodium_100g"),
        "fruits_vegetables_nuts_estimate":    get("fruits-vegetables-nuts-estimate_100g"),
        "fruits_vegetables_legumes_estimate": get("fruits-vegetables-legumes-estimate_100g"),
        "nova_group":                         get("nova-group"),
        "date_create":                        now,
        "name_create":                        creator,
    }


def map_images(
    p: dict, db_id: int, public_id: str, now: datetime, creator: str
) -> list:
    images_data = p.get("images") or {}
    base_url    = _off_image_base_url(str(p.get("code", "")))
    rows        = []

    def _make_row(imgid, image_type, sizes, is_selected: int) -> dict:
        return {
            "id_public_product_image": str(uuid.uuid4()),
            "id_product":              db_id,
            "id_public_product":       public_id,
            "imgid":                   str(imgid),
            "image_type":              image_type,
            "url_display": f"{base_url}/{imgid}.400.jpg"  if sizes.get("400")  else
                           f"{base_url}/{imgid}.full.jpg" if sizes.get("full") else None,
            "url_small":   f"{base_url}/{imgid}.200.jpg"  if sizes.get("200")  else None,
            "url_thumb":   f"{base_url}/{imgid}.100.jpg"  if sizes.get("100")  else None,
            "is_selected": is_selected,
            "date_create": now,
            "name_create": creator,
        }

    # ── Selected images (front / nutrition / ingredients / packaging) ─────────
    for image_type, lang_dict in (images_data.get("selected") or {}).items():
        if not isinstance(lang_dict, dict):
            continue
        for img_data in lang_dict.values():
            if not isinstance(img_data, dict):
                continue
            imgid = img_data.get("imgid")
            sizes = img_data.get("sizes") or {}
            if imgid and (sizes.get("400") or sizes.get("full")):
                rows.append(_make_row(imgid, image_type, sizes, is_selected=1))

    # ── Uploaded (raw) images — skip already-selected imgids ─────────────────
    selected_ids = {r["imgid"] for r in rows}
    for imgid, img_data in (images_data.get("uploaded") or {}).items():
        if not isinstance(img_data, dict) or imgid in selected_ids:
            continue
        sizes = img_data.get("sizes") or {}
        if sizes.get("400") or sizes.get("full"):
            rows.append(_make_row(imgid, "raw", sizes, is_selected=0))

    return rows


def map_ingredients(
    p: dict, db_id: int, public_id: str, now: datetime, creator: str
) -> list:
    return [
        {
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
        }
        for rank, ing in enumerate(p.get("ingredients") or [], start=1)
    ]


def map_languages(
    p: dict, db_id: int, public_id: str, now: datetime, creator: str
) -> list:
    return [
        {
            "id_public_product_language": str(uuid.uuid4()),
            "id_product":                  db_id,
            "id_public_product":           public_id,
            "language_tag":                tag,
            "language_code":               tag[:2] if tag else None,
            "field_count":                 count,
            "date_create":                 now,
            "name_create":                 creator,
        }
        for tag, count in (p.get("languages") or {}).items()
    ]


def map_contributors(
    p: dict, db_id: int, public_id: str, now: datetime, creator: str
) -> list:
    rows    = []
    creator_name  = p.get("creator")
    last_editor   = p.get("last_editor")

    def _row(username, role):
        return {
            "id_public_product_contributor": str(uuid.uuid4()),
            "id_product":                    db_id,
            "id_public_product":             public_id,
            "username":                      username,
            "role":                          role,
            "date_create":                   now,
            "name_create":                   creator,
        }

    if creator_name:
        rows.append(_row(creator_name, "creator"))
    if last_editor and last_editor != creator_name:
        rows.append(_row(last_editor, "editor"))

    return rows