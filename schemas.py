from pydantic import BaseModel
from typing import Optional
from datetime import datetime

class ProductBase(BaseModel):
    barcode: str
    name: str
    brand: Optional[str] = None
    category: Optional[str] = None

class ProductCreate(ProductBase):
    pass

class ProductUpdate(BaseModel):
    name: Optional[str] = None
    brand: Optional[str] = None

class ProductResponse(ProductBase):
    id: int
    energy_kcal: Optional[float]
    protein: Optional[float]
    fat: Optional[float]
    carbs: Optional[float]
    image_url: Optional[str]
    ingredients: Optional[str]
    country: Optional[str]
    created_at: datetime
    updated_at: datetime
    
    class Config:
        from_attributes = True

class SearchResponse(BaseModel):
    total: int
    page: int
    products: list[ProductResponse]