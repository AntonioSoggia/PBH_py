import redis
import json
from typing import Optional, Dict, Any

# Connect to Redis
redis_client = redis.Redis(
    host='localhost',
    port=6379,
    db=0,
    decode_responses=True
)

class CacheManager:
    PRODUCT_TTL = 86400  # 24 hours
    SEARCH_TTL = 3600    # 1 hour
    
    @staticmethod
    def get_product(barcode: str) -> Optional[Dict[str, Any]]:
        """Get product from cache"""
        key = f"product:{barcode}"
        data = redis_client.get(key)
        return json.loads(data) if data else None
    
    @staticmethod
    def set_product(barcode: str, data: Dict[str, Any]):
        """Cache product for 24 hours"""
        key = f"product:{barcode}"
        redis_client.setex(
            key,
            CacheManager.PRODUCT_TTL,
            json.dumps(data, default=str)
        )
    
    @staticmethod
    def get_search(query: str, page: int) -> Optional[Dict]:
        """Get search results from cache"""
        key = f"search:{query}:page:{page}"
        data = redis_client.get(key)
        return json.loads(data) if data else None
    
    @staticmethod
    def set_search(query: str, page: int, data: Dict):
        """Cache search results for 1 hour"""
        key = f"search:{query}:page:{page}"
        redis_client.setex(
            key,
            CacheManager.SEARCH_TTL,
            json.dumps(data, default=str)
        )
    
    @staticmethod
    def invalidate_product(barcode: str):
        """Clear cache when product is updated"""
        redis_client.delete(f"product:{barcode}")