# mappers.py

import uuid
import logging
from datetime import datetime

logger = logging.getLogger(__name__)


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


def off_root_fields(p: dict, public_id: str, now: datetime, creator: str) -> list[dict]:
    """The product root — one flat dict, already flat in OFF."""
    return [{
        **p,
        "id_public_product": public_id,
        **_etl(now, creator),
    }]


def off_ingredients(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    result = []
    for rank, ing in enumerate(p.get("ingredients") or [], start=1):
        result.append({
            **ing,
            "id_public_product_ingredient": str(uuid.uuid4()),
            "rank": rank,
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })
    return result


def off_images(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    images_data = p.get("images") or {}
    base_url    = _image_base_url(p.get("code", ""))
    result      = []

    def _flat(imgid, img_type, sizes, is_selected):
        return {
            "imgid":       str(imgid),
            "image_type":  img_type,
            "is_selected": is_selected,
            "url_display": (
                f"{base_url}/{imgid}.400.jpg" if sizes.get("400") else
                f"{base_url}/{imgid}.full.jpg" if sizes.get("full") else None
            ),
            "url_small": f"{base_url}/{imgid}.200.jpg" if sizes.get("200") else None,
            "url_thumb": f"{base_url}/{imgid}.100.jpg" if sizes.get("100") else None,
            "id_public_product_selected_image": str(uuid.uuid4()),
            **_parent(db_id, public_id),
            **_etl(now, creator),
        }

    for img_type, lang_dict in (images_data.get("selected") or {}).items():
        if not isinstance(lang_dict, dict):
            continue
        for img_data in lang_dict.values():
            if not isinstance(img_data, dict):
                continue
            imgid = img_data.get("imgid")
            sizes = img_data.get("sizes") or {}
            if imgid and (sizes.get("400") or sizes.get("full")):
                result.append(_flat(imgid, img_type, sizes, 1))

    selected_ids = {r["imgid"] for r in result}
    for imgid, img_data in (images_data.get("uploaded") or {}).items():
        if not isinstance(img_data, dict) or imgid in selected_ids:
            continue
        sizes = img_data.get("sizes") or {}
        if sizes.get("400") or sizes.get("full"):
            result.append(_flat(imgid, "raw", sizes, 0))

    return result


def off_languages(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    result = []
    for tag, count in (p.get("languages") or {}).items():
        result.append({
            "language_tag":  tag,
            "language_code": tag[:2] if tag else None,
            "field_count":   count,
            "id_public_product_language": str(uuid.uuid4()),
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })
    return result


def off_contributors(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    result = []
    seen   = set()
    for username, role in [(p.get("creator"), "creator"), (p.get("last_editor"), "editor")]:
        if not username or username in seen:
            continue
        seen.add(username)
        result.append({
            "username": username,
            "role":     role,
            "id_public_product_contributor": str(uuid.uuid4()),
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })
    return result

def off_nutriscores(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    nutri_data = p.get("nutriscore_data") or {}
    grade = p.get("nutriscore_grade")
    score = p.get("nutriscore_score")

    if not grade and not nutri_data:
        return []

    # On récupère la version fournie par OFF, sinon on met "unknown" pour éviter l'erreur NOT NULL
    version = p.get("nutriscore_version") or "unknown"

    return [{
        "id_public_product_nutriscore": str(uuid.uuid4()),
        "version": str(version),  # <--- L'AJOUT EST ICI
        "grade": grade,
        "score": score,
        "energy_points": nutri_data.get("energy_points"),
        "sugars_points": nutri_data.get("sugars_points"),
        "saturated_fat_points": nutri_data.get("saturated_fat_points"),
        "sodium_points": nutri_data.get("sodium_points"),
        "fiber_points": nutri_data.get("fiber_points"),
        "proteins_points": nutri_data.get("proteins_points"),
        **_parent(db_id, public_id),
        **_etl(now, creator),
    }]


def off_ecoscores(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    eco_data = p.get("ecoscore_data") or {}
    grade = p.get("ecoscore_grade")
    score = p.get("ecoscore_score")

    if not grade and not eco_data:
        return []

    agri = eco_data.get("agribalyse") or {}

    return [{
        "id_public_product_ecoscore": str(uuid.uuid4()),
        "grade": grade,
        "score": score,
        "agribalyse_food_code": agri.get("agribalyse_food_code"),
        "agribalyse_proxy_food_code": agri.get("agribalyse_proxy_food_code"),
        "status": eco_data.get("status"),
        **_parent(db_id, public_id),
        **_etl(now, creator),
    }]


def off_ecoscore_by_countries(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    eco_data = p.get("ecoscore_data") or {}
    grade = p.get("ecoscore_grade")
    score = p.get("ecoscore_score")

    if not grade:
        return []
        
    adjustments = eco_data.get("adjustments") or {}
    origins = adjustments.get("origins_of_ingredients") or {}

    return [{
        "id_public_product_ecoscore_country": str(uuid.uuid4()),
        "country_code": "world", # Fallback global par défaut
        "score": score,
        "grade": grade,
        "transportation_score": origins.get("transportation_score"),
        "transportation_value": origins.get("transportation_value"),
        "origins_value": origins.get("value"),
        **_parent(db_id, public_id),
        **_etl(now, creator),
    }]


def off_packaging(p: dict, db_id: int, public_id: str, now: datetime, creator: str) -> list[dict]:
    # 1. On cherche d'abord la donnée moderne (Tableau de dictionnaires)
    pack_data = p.get("packagings")
    
    result = []
    
    if isinstance(pack_data, list) and len(pack_data) > 0:
        for pack in pack_data:
            if not isinstance(pack, dict):
                continue
            result.append({
                "id_public_product_packaging": str(uuid.uuid4()),
                "shape": pack.get("shape"),
                "material": pack.get("material"),
                "recycling": pack.get("recycling"),
                "quantity": pack.get("quantity_per_portion"),
                "weight": pack.get("weight_measured"),
                **_parent(db_id, public_id),
                **_etl(now, creator),
            })
        return result

    old_pack_text = p.get("packaging")
    pack_tags = p.get("packaging_tags")
    
    fallback_text = old_pack_text if old_pack_text else (", ".join(pack_tags) if pack_tags else None)
    
    if fallback_text:
        result.append({
            "id_public_product_packaging": str(uuid.uuid4()),
            "shape": str(fallback_text)[:255],  # On le met dans 'shape' par défaut
            **_parent(db_id, public_id),
            **_etl(now, creator),
        })
        
    return result

CHILD_DATA_PRODUCERS = [
    off_ingredients,
    off_images,
    off_languages,
    off_nutriscores,           # <-- NOUVEAU
    off_ecoscores,             # <-- NOUVEAU
    off_ecoscore_by_countries, # <-- NOUVEAU
#    off_packaging
]