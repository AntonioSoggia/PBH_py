from fastapi import FastAPI, Depends, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import desc
import logging
from datetime import datetime

from models import Product, get_db
from schemas import ProductResponse, SearchResponse
from cache import CacheManager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="OpenFoodFacts API",
    version="2.0.0",
    description="Enterprise-grade food database API"
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/v2/health")
async def health():
    """Health check"""
    return {"status": "ok", "service": "OpenFoodFacts API v2.0"}


@app.get("/api/v2/products/{barcode}", response_model=ProductResponse)
async def get_product(barcode: str, db: Session = Depends(get_db)):
    """Get product by barcode"""
    
    # Check cache first
    cached = CacheManager.get_product(barcode)
    if cached:
        logger.info(f"📦 Cache hit: {barcode}")
        return cached
    
    # Check database
    product = db.query(Product).filter(Product.barcode == barcode).first()
    
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    
    # Cache it
    CacheManager.set_product(barcode, product)
    logger.info(f"💾 Cached: {barcode}")
    
    return product


@app.get("/api/v2/products/search", response_model=SearchResponse)
async def search_products(
    q: str = Query(..., min_length=2),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """Search products"""
    
    # Check cache
    cached = CacheManager.get_search(q, page)
    if cached:
        logger.info(f"🔍 Cache hit search: {q}")
        return cached
    
    # Database query
    offset = (page - 1) * limit
    
    total = db.query(Product).filter(
        Product.name.ilike(f"%{q}%")
    ).count()
    
    products = db.query(Product).filter(
        Product.name.ilike(f"%{q}%")
    ).order_by(
        desc(Product.avg_rating)
    ).offset(offset).limit(limit).all()
    
    result = SearchResponse(
        total=total,
        page=page,
        limit=limit,
        pages=(total + limit - 1) // limit,
        products=products
    )
    
    # Cache results
    CacheManager.set_search(q, page, result.dict())
    
    return result


@app.post("/api/v2/products/{barcode}/update")
async def update_product(
    barcode: str,
    data: dict,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Update product"""
    
    product = db.query(Product).filter(Product.barcode == barcode).first()
    
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    
    # Update fields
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
    logger.info(f"✅ Updated: {barcode}")
    
    return {"status": "updated", "barcode": barcode}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, workers=1)