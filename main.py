from fastapi import FastAPI, Depends, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import desc
import logging
import httpx
from datetime import datetime
import os
from dotenv import load_dotenv

from models import Product, get_db
from cache import CacheManager

load_dotenv()

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
logging.basicConfig(level=getattr(logging, LOG_LEVEL))
logger = logging.getLogger(__name__)

ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
JAVA_BACKEND_URL = os.getenv("JAVA_BACKEND_URL", "http://51.75.125.181:8080")

app = FastAPI(
    title="PBH Food Data Microservice",
    version="2.0.0",
    description="OpenFoodFacts microservice for ichthys.group",
    docs_url="/docs" if ENVIRONMENT != "production" else None,
    redoc_url="/redoc" if ENVIRONMENT != "production" else None,
)

# CORS for ichthys.group
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://ichthys.group",
        "https://www.ichthys.group",
        f"http://51.75.125.181:8080",  # Java backend
        f"http://51.75.125.181:5000",  # C# backend
    ] if ENVIRONMENT == "production" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─────────────────────────────────────────────
# Health Check
# ─────────────────────────────────────────────
@app.get("/api/v2/health")
async def health():
    return {
        "status": "ok",
        "service": "PBH Food Microservice v2.0",
        "domain": "ichthys.group",
        "environment": ENVIRONMENT
    }


# ─────────────────────────────────────────────
# Product Endpoints
# ─────────────────────────────────────────────
@app.get("/api/v2/products/{barcode}")
async def get_product(barcode: str, db: Session = Depends(get_db)):
    """Get product by barcode"""

    # Check cache
    cached = CacheManager.get_product(barcode)
    if cached:
        logger.info(f"📦 Cache hit: {barcode}")
        return cached

    # Check PostgreSQL
    product = db.query(Product).filter(Product.barcode == barcode).first()

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    # Cache it
    CacheManager.set_product(barcode, product)
    return product


@app.get("/api/v2/products/search")
async def search_products(
    q: str = Query(..., min_length=2),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """Search products"""

    cached = CacheManager.get_search(q, page)
    if cached:
        return cached

    offset = (page - 1) * limit

    total = db.query(Product).filter(
        Product.name.ilike(f"%{q}%")
    ).count()

    products = db.query(Product).filter(
        Product.name.ilike(f"%{q}%")
    ).order_by(
        desc(Product.avg_rating)
    ).offset(offset).limit(limit).all()

    result = {
        "total": total,
        "page": page,
        "limit": limit,
        "pages": (total + limit - 1) // limit,
        "products": [
            {
                "id": p.id,
                "barcode": p.barcode,
                "name": p.name,
                "brand": p.brand,
                "category": p.category,
                "energy_kcal": p.energy_kcal,
                "protein": p.protein,
                "fat": p.fat,
                "carbs": p.carbs,
                "image_url": p.image_url,
                "our_price": p.our_price,
                "in_stock": p.in_stock,
                "avg_rating": p.avg_rating,
            }
            for p in products
        ]
    }

    CacheManager.set_search(q, page, result)
    return result


@app.post("/api/v2/products/{barcode}/update")
async def update_product(
    barcode: str,
    data: dict,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Update product and notify Java/C# backend"""

    product = db.query(Product).filter(Product.barcode == barcode).first()

    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    # Update custom fields
    if 'our_price' in data:
        product.our_price = data['our_price']
    if 'in_stock' in data:
        product.in_stock = data['in_stock']
    if 'our_category' in data:
        product.our_category = data['our_category']
    if 'warehouse_location' in data:
        product.warehouse_location = data['warehouse_location']

    product.updated_at = datetime.utcnow()
    db.commit()

    # Invalidate cache
    CacheManager.invalidate_product(barcode)

    # Notify Java/C# backend in background
    background_tasks.add_task(notify_backend, barcode, data)

    return {"status": "updated", "barcode": barcode}


# ─────────────────────────────────────────────
# Backend Integration
# ─────────────────────────────────────────────
async def notify_backend(barcode: str, data: dict):
    """Notify Java/C# backend of product updates"""
    try:
        async with httpx.AsyncClient() as client:
            await client.post(
                f"{JAVA_BACKEND_URL}/api/v1/products/sync",
                json={"barcode": barcode, "data": data},
                timeout=10
            )
        logger.info(f"✅ Backend notified: {barcode}")
    except Exception as e:
        logger.error(f"❌ Backend notification failed: {e}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8000,
        workers=4,
        reload=ENVIRONMENT == "development"
    )