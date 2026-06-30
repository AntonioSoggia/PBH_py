# mappers.py

import uuid
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

# A dedicated namespace for generating deterministic relationships in the ETL
NAMESPACE_OFF = uuid.UUID('6ba7b810-9dad-11d1-80b4-00c04fd430c8')

def gen_id(*args) -> str:
    """
    Creates a Deterministic UUID.
    By hashing the same inputs (e.g., ProductID + 'nutriscore'), we get the exact same UUID.
    This guarantees parent-child tables link together perfectly without querying the database!
    """
    return str(uuid.uuid5(NAMESPACE_OFF, "_".join(str(a) for a in args)))


def _etl(now: datetime, creator: str) -> dict:
    return {"date_create": now, "name_create": creator}


def _parent(db_id: int, public_id: str) -> dict:
    return {"id_product": db_id, "id_public_product": public_id}


def _image_base_url(code: str) -> str:
    code = str(code).strip()
    if len(code) > 8:
        path = "/".join([code[0:3], code[3:6], code[6:9], code[9:]])
    else:
        path = code
    return f"https://images.openfoodfacts.org/images/products/{path}"


# ── Core Root (Parent Table) ──────────────────────────────────────────────────

def off_root_fields(p: dict, public_id: str, now: datetime, creator: str) -> list[dict]:
    """
    Maps directly to `tb_products`. 
    NOTE: Integer IDs (like id_nutriscore_tag) are left NULL intentionally. 
    They should be linked via SQL post-processing.
    """
    return [{
        **p,
        "id_public_product": public_id,
        "code": p.get("code"),
        "product_name": p.get("product_name"),
        "generic_name": p.get("generic_name"),
        "brands": p.get("brands"),
        "lang": p.get("lang"),
        "packagings_complete": p.get("packagings_complete", 0),
        "packagings_n": p.get("packagings_n", 0),
        "nutriscore_grade": p.get("nutriscore_grade"),
        "nutriscore_score": p.get("nutriscore_score"),
        "nutriscore_score_opposite": p.get("nutriscore_score_opposite"),
        "nutriscore_version": p.get("nutriscore_version"),
        "ecoscore_grade": p.get("ecoscore_grade"),
        "ecoscore_score": p.get("ecoscore_score"),
        "ingredients_n": p.get("ingredients_n"),
        "ingredients_lc": p.get("ingredients_lc"),
        "known_ingredients_n": p.get("known_ingredients_n"),
        "unknown_ingredients_n": p.get("unknown_ingredients_n"),
        "pnns_groups_1": p.get("pnns_groups_1"),
        "pnns_groups_2": p.get("pnns_groups_2"),
        "food_groups": p.get("food_groups"),
        **_etl(now, creator),
    }]


# ── Child Tables ──────────────────────────────────────────────────────────────

def off_ingredients(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """Maps to tb_product_ingredients"""
    result = []
    for rank, ing in enumerate(p.get("ingredients") or [], start=1):
        result.append({
            "id_public_product_ingredient": gen_id(public_id, "ingredient", rank, ing.get("id", "")),
            "rank": rank,
            "ingredient_tag_id": ing.get("id"),
            "text": ing.get("text"),
            "ciqual_food_code": ing.get("ciqual_food_code"),
            "ciqual_proxy_food_code": ing.get("ciqual_proxy_food_code"),
            "ecobalyse_code": ing.get("ecobalyse_code"),
            "percent_estimate": ing.get("percent_estimate"),
            "percent_min": ing.get("percent_min"),
            "percent_max": ing.get("percent_max"),
            "vegan": str(ing.get("vegan", ""))[:50] if ing.get("vegan") else None,
            "vegetarian": str(ing.get("vegetarian", ""))[:50] if ing.get("vegetarian") else None,
            "is_in_taxonomy": ing.get("is_in_taxonomy"),
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })
    return result


def off_images(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """
    Outputs TWO dictionaries simultaneously:
    1. tb_product_selected_images
    2. tb_product_images_url (Linked perfectly using deterministic IDs)
    """
    images_data = p.get("images") or {}
    base_url    = _image_base_url(p.get("code", ""))
    result      = []

    for img_type, lang_dict in (images_data.get("selected") or {}).items():
        if not isinstance(lang_dict, dict): continue
        
        for lang, img_data in lang_dict.items():
            if not isinstance(img_data, dict): continue
            
            imgid = img_data.get("imgid")
            if not imgid: continue

            # Generate a deterministic ID for the parent Selected Image
            pub_img_id = gen_id(public_id, "selected_image", img_type, lang)
            
            result.append({
                "id_public_product_selected_image": pub_img_id,
                "image_type": img_type,
                **_parent(db_id, public_id),
                **_etl(now, creator),
            })

            # Create Child URLs linked directly to the deterministic parent ID
            for size, _ in (img_data.get("sizes") or {}).items():
                result.append({
                    "id_public_product_image_url": gen_id(pub_img_id, size),
                    "id_public_product_selected_image": pub_img_id, # Safely links!
                    "size": str(size),
                    "lang": lang,
                    "url": f"{base_url}/{imgid}.{size}.jpg",
                    **_etl(now, creator), # No _parent() needed for this sub-child
                })

    return result


def off_languages(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """Maps to tb_product_languages"""
    result = []
    for tag in (p.get("languages") or {}).keys():
        result.append({
            "id_public_product_language": gen_id(public_id, "lang", tag),
            "language_code": tag[:2] if tag else None,
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })
    return result


def off_nutriscores(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """Maps to tb_product_nutriscores"""
    nd = p.get("nutriscore_data") or {}
    grade = p.get("nutriscore_grade")
    
    if not grade and not nd: return []

    return [{
        "id_public_product_nutriscore": gen_id(public_id, "nutriscore_root"),
        "version": str(p.get("nutriscore_version") or "unknown"),
        "grade": grade,
        "score": p.get("nutriscore_score"),
        "preparation": nd.get("preparation"),
        "estimated": nd.get("estimated"),
        "category_available": nd.get("category_available"),
        "nutrients_available": nd.get("nutrients_available"),
        "nutriscore_applicable": nd.get("nutriscore_applicable"),
        "nutriscore_computed": nd.get("nutriscore_computed"),
        "negative_points": nd.get("negative_points"),
        "negative_points_max": nd.get("negative_points_max"),
        "positive_points": nd.get("positive_points"),
        "positive_points_max": nd.get("positive_points_max"),
        "is_beverage": nd.get("is_beverage"),
        "is_cheese": nd.get("is_cheese"),
        "is_fat_oil_nuts_seeds": nd.get("is_fat_oil_nuts_seeds"),
        "is_red_meat_product": nd.get("is_red_meat_product"),
        "is_water": nd.get("is_water"),
        "count_proteins": nd.get("count_proteins"),
        "count_proteins_reason": nd.get("count_proteins_reason"),
        **_parent(db_id, public_id),
        **_etl(now, creator),
    }]


def off_nutriscore_components(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """Maps to tb_product_nutriscore_components"""
    nd = p.get("nutriscore_data") or {}
    components = nd.get("components")
    if not isinstance(components, dict): return []

    # Get the exact ID of the parent Nutriscore generated above
    id_pub_nutri = gen_id(public_id, "nutriscore_root")

    result = []
    for comp_type in ["negative", "positive"]:
        for comp in components.get(comp_type, []):
            comp_key = comp.get("id")
            result.append({
                "id_public_product_nutriscore_component": gen_id(id_pub_nutri, comp_type, comp_key),
                "id_public_product_nutriscore": id_pub_nutri, # Perfect link!
                "component_type": comp_type,
                "component_key": comp_key,
                "value": comp.get("value"),
                "unit": comp.get("unit"),
                "points": comp.get("points"),
                "points_max": comp.get("points_max"),
                **_etl(now, creator),
            })
    return result


def off_ecoscores(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """Maps to tb_product_ecoscores"""
    eco_data = p.get("ecoscore_data") or {}
    agri = eco_data.get("agribalyse") or {}
    adj = eco_data.get("adjustments") or {}
    pack = adj.get("packaging") or {}
    prod = adj.get("production_system") or {}
    origins = adj.get("origins_of_ingredients") or {}
    prev = eco_data.get("previous_data") or {}
    grade = p.get("ecoscore_grade")
    
    if not grade and not eco_data: return []

    return [{
        "id_public_product_ecoscore": gen_id(public_id, "ecoscore_root"),
        "agribalyse_food_code": agri.get("agribalyse_food_code"),
        "agribalyse_name_en": agri.get("name_en"),
        "agribalyse_name_fr": agri.get("name_fr"),
        "agribalyse_score": agri.get("score"),
        "agribalyse_dqr": agri.get("dqr"),
        "agribalyse_version": agri.get("version"),
        "is_beverage": agri.get("is_beverage"),
        
        "co2_total": agri.get("co2_total"),
        "co2_agriculture": agri.get("co2_agriculture"),
        "co2_packaging": agri.get("co2_packaging"),
        "co2_processing": agri.get("co2_processing"),
        "co2_transportation": agri.get("co2_transportation"),
        "co2_distribution": agri.get("co2_distribution"),
        "co2_consumption": agri.get("co2_consumption"),
        
        "ef_total": agri.get("ef_total"),
        "ef_agriculture": agri.get("ef_agriculture"),
        "ef_packaging": agri.get("ef_packaging"),
        "ef_processing": agri.get("ef_processing"),
        "ef_transportation": agri.get("ef_transportation"),
        "ef_distribution": agri.get("ef_distribution"),
        "ef_consumption": agri.get("ef_consumption"),
        
        "epi_score": adj.get("epi_score"),
        "epi_value": adj.get("epi_value"),
        "transportation_score": origins.get("transportation_score"),
        "transportation_value": origins.get("transportation_value"),
        "origins_value": origins.get("value"),
        "packaging_score": pack.get("score"),
        "packaging_value": pack.get("value"),
        "packaging_warning": pack.get("warning"),
        "non_recyclable_and_non_biodegradable_materials": pack.get("non_recyclable_and_non_biodegradable_materials"),
        "production_system_value": prod.get("value"),
        "production_system_warning": prod.get("warning"),
        
        "previous_score": prev.get("score"),
        "previous_grade": prev.get("grade"),
        "previous_agribalyse_version": (prev.get("agribalyse") or {}).get("version"),
        
        "ecoscore_score": p.get("ecoscore_score"),
        "ecoscore_grade": grade,
        "missing_data_warning": eco_data.get("missing_data_warning"),
        "status": eco_data.get("status"),
        **_parent(db_id, public_id),
        **_etl(now, creator),
    }]


def off_ecoscore_by_countries(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """Maps to tb_product_ecoscore_by_countries"""
    eco_data = p.get("ecoscore_data") or {}
    grade = p.get("ecoscore_grade")
    if not grade: return []
        
    origins_dict = (eco_data.get("adjustments") or {}).get("origins_of_ingredients") or {}
    aggregated = origins_dict.get("aggregated_origins") or []

    result = []
    
    for country in aggregated:
        c_code = country.get("origin", "world")
        result.append({
            "id_public_product_ecoscore_country": gen_id(public_id, "ecoscore_country", c_code),
            "country_code": c_code,
            "score": p.get("ecoscore_score"),
            "grade": grade,
            "transportation_score": origins_dict.get("transportation_score"),
            "transportation_value": origins_dict.get("transportation_value"),
            "origins_value": origins_dict.get("value"),
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })

    if not result:
        result.append({
            "id_public_product_ecoscore_country": gen_id(public_id, "ecoscore_country", "world"),
            "country_code": "world",
            "score": p.get("ecoscore_score"),
            "grade": grade,
            "transportation_score": origins_dict.get("transportation_score"),
            "transportation_value": origins_dict.get("transportation_value"),
            "origins_value": origins_dict.get("value"),
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })

    return result


def off_packaging(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """Maps to tb_product_packaging"""
    pack_data = p.get("packagings")
    result = []
    
    if isinstance(pack_data, list) and len(pack_data) > 0:
        for idx, pack in enumerate(pack_data):
            if not isinstance(pack, dict): continue
            result.append({
                "id_public_product_packaging": gen_id(public_id, "packaging", idx),
                "shape": pack.get("shape"),
                "material": pack.get("material"),
                "food_contact": pack.get("food_contact_material") or pack.get("food_contact"),
                "recycling": pack.get("recycling"),
                "non_recyclable_and_non_biodegradable": pack.get("non_recyclable_and_non_biodegradable"),
                "environmental_score_material_score": pack.get("environmental_score_material_score"),
                "environmental_score_shape_ratio": pack.get("environmental_score_shape_ratio"),
                **_parent(db_id, public_id),
                **_etl(now, creator),
            })
        return result

    # Fallback to older OFF packaging format
    fallback = p.get("packaging")
    if fallback:
        result.append({
            "id_public_product_packaging": gen_id(public_id, "packaging", "fallback"),
            "shape": str(fallback)[:255],
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })
        
    return result


def off_product_tags(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    """
    Harvests all array tags from OFF to build your tb_product_tags master dictionary.
    NOTE: tb_product_tags MUST have a UNIQUE constraint on (tag_type, tag_value) 
    and DB inserts must use INSERT IGNORE for this to work correctly!
    """
    result = []
    tag_mappings = {
        "category": p.get("categories_tags"),
        "label":    p.get("labels_tags"),
        "allergen": p.get("allergens_tags"),
        "trace":    p.get("traces_tags"),
        "additive": p.get("additives_tags"),
        "country":  p.get("countries_tags"),
        "store":    p.get("stores_tags"),
        "brand":    p.get("brands_tags")
    }

    for tag_type, tags_array in tag_mappings.items():
        if not isinstance(tags_array, list): continue
            
        for tag_value in tags_array:
            if not tag_value or not isinstance(tag_value, str): continue
                
            pub_tag_id = gen_id("master_tag", tag_type, tag_value)
            
            result.append({
                "id_public_product_tag": pub_tag_id,
                "tag_type": tag_type,
                "tag_value": tag_value[:255],
                **_etl(now, creator),
            })

    return result


# ── Producer List for main.py Router ──────────────────────────────────────────

CHILD_DATA_PRODUCERS = [
    off_ingredients,
    off_images,
    off_languages,
    off_nutriscores,
    off_nutriscore_components,
    off_ecoscores,
    off_ecoscore_by_countries,
    off_packaging,
    off_product_tags
]