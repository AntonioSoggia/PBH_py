import requests
import logging
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
import time

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class OpenFoodFactsService:
    BASE_URL = "https://world.openfoodfacts.org/api/v0"
    RATE_LIMIT_DELAY = 0.5  # seconds between requests
    
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'MyApp/1.0 (your_email@example.com)'
        })
        self.last_request_time = 0
    
    def _respect_rate_limit(self):
        """Ensure we don't hammer their API"""
        elapsed = time.time() - self.last_request_time
        if elapsed < self.RATE_LIMIT_DELAY:
            time.sleep(self.RATE_LIMIT_DELAY - elapsed)
        self.last_request_time = time.time()
    
    def get_product_by_barcode(self, barcode: str) -> Optional[Dict[str, Any]]:
        """
        Fetch product by barcode
        """
        self._respect_rate_limit()
        
        try:
            url = f"{self.BASE_URL}/product/{barcode}.json"
            response = self.session.get(url, timeout=10)
            response.raise_for_status()
            
            data = response.json()
            
            if data.get('status') == 0:
                logger.warning(f"Product not found: {barcode}")
                return None
            
            return self._parse_product(data.get('product', {}))
        
        except requests.exceptions.RequestException as e:
            logger.error(f"Error fetching product {barcode}: {e}")
            return None
    
    def search_products(self, query: str, page: int = 1, limit: int = 20) -> Optional[Dict]:
        """
        Search for products
        """
        self._respect_rate_limit()
        
        try:
            url = f"{self.BASE_URL}/cgi/search.pl"
            params = {
                'search_terms': query,
                'page': page,
                'page_size': limit,
                'json': 1
            }
            
            response = self.session.get(url, params=params, timeout=10)
            response.raise_for_status()
            
            data = response.json()
            
            return {
                'total': data.get('count', 0),
                'page': page,
                'products': [self._parse_product(p) for p in data.get('products', [])]
            }
        
        except requests.exceptions.RequestException as e:
            logger.error(f"Error searching products: {e}")
            return None
    
    def _parse_product(self, product: Dict) -> Dict[str, Any]:
        """
        Extract relevant fields from raw product data
        """
        return {
            'barcode': product.get('code'),
            'name': product.get('product_name'),
            'brand': product.get('brands'),
            'category': product.get('categories'),
            'energy_kcal': product.get('nutriments', {}).get('energy-kcal_100g'),
            'protein': product.get('nutriments', {}).get('proteins_100g'),
            'fat': product.get('nutriments', {}).get('fat_100g'),
            'carbs': product.get('nutriments', {}).get('carbohydrates_100g'),
            'image_url': product.get('image_front_url'),
            'ingredients': product.get('ingredients_text'),
            'country': product.get('country'),
            'updated_at': datetime.now().isoformat()
        }

# Create singleton instance
off_service = OpenFoodFactsService()