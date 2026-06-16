import gzip
import json
import logging
import requests
from datetime import datetime
import pymysql
from sqlalchemy import create_engine, text

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Connect directly to your colleague's MySQL database
MYSQL_URL = "mysql+pymysql://UserPBH:R8m$K2p!Zq4L@51.75.125.181:3306/DB_PBH"
engine = create_engine(MYSQL_URL)

def create_off_table():
    """Create the OFF (OpenFoodFacts) table if it doesn't exist"""
    
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS OFF (
                id INT AUTO_INCREMENT PRIMARY KEY,
                barcode VARCHAR(100) UNIQUE NOT NULL,
                name VARCHAR(500),
                brand VARCHAR(200),
                category VARCHAR(500),
                energy_kcal FLOAT,
                protein FLOAT,
                fat FLOAT,
                carbs FLOAT,
                fiber FLOAT,
                sodium FLOAT,
                sugar FLOAT,
                image_url VARCHAR(1000),
                ingredients TEXT,
                allergens VARCHAR(500),
                country VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                INDEX idx_barcode (barcode),
                INDEX idx_name (name)
            );
        """))
        conn.commit()
        logger.info("✅ OFF table created or already exists")

def sync_openfoodfacts(limit: int = 5000):
    """Download OpenFoodFacts and push to MySQL OFF table"""
    
    url = "https://world.openfoodfacts.org/data/off-products.jsonl.gz"
    headers = {'User-Agent': 'MyFoodApp/1.0 (contact: your-email@example.com)'}
    
    logger.info(f"📥 Downloading OpenFoodFacts...")
    
    try:
        response = requests.get(url, stream=True, timeout=60, headers=headers)
        response.raise_for_status()
    except Exception as e:
        logger.error(f"❌ Download failed: {e}")
        return
    
    count = 0
    skipped = 0
    batch = []
    batch_size = 500
    
    try:
        with engine.connect() as conn:
            with gzip.open(response.raw, 'rt', encoding='utf-8') as f:
                for line in f:
                    if count >= limit:
                        break
                    
                    try:
                        data = json.loads(line)
                        
                        barcode = data.get('code')
                        name = data.get('product_name')
                        
                        if not barcode or not name:
                            skipped += 1
                            continue
                        
                        nutriments = data.get('nutriments', {})
                        
                        # Build INSERT statement
                        insert_sql = text("""
                            INSERT INTO OFF 
                            (barcode, name, brand, category, energy_kcal, protein, fat, carbs, 
                             fiber, sodium, sugar, image_url, ingredients, allergens, country)
                            VALUES 
                            (:barcode, :name, :brand, :category, :energy_kcal, :protein, :fat, :carbs,
                             :fiber, :sodium, :sugar, :image_url, :ingredients, :allergens, :country)
                            ON DUPLICATE KEY UPDATE
                            name = VALUES(name),
                            updated_at = NOW()
                        """)
                        
                        conn.execute(insert_sql, {
                            'barcode': str(barcode)[:100],
                            'name': str(name)[:500],
                            'brand': str(data.get('brands', ''))[:200] if data.get('brands') else None,
                            'category': str(data.get('categories', ''))[:500] if data.get('categories') else None,
                            'energy_kcal': safe_float(nutriments.get('energy-kcal_100g')),
                            'protein': safe_float(nutriments.get('proteins_100g')),
                            'fat': safe_float(nutriments.get('fat_100g')),
                            'carbs': safe_float(nutriments.get('carbohydrates_100g')),
                            'fiber': safe_float(nutriments.get('fiber_100g')),
                            'sodium': safe_float(nutriments.get('sodium_100g')),
                            'sugar': safe_float(nutriments.get('sugars_100g')),
                            'image_url': data.get('image_front_url'),
                            'ingredients': str(data.get('ingredients_text', ''))[:5000] if data.get('ingredients_text') else None,
                            'allergens': str(data.get('allergens', ''))[:500] if data.get('allergens') else None,
                            'country': str(data.get('countries', ''))[:100] if data.get('countries') else None,
                        })
                        
                        count += 1
                        
                        # Commit every batch_size records
                        if count % batch_size == 0:
                            conn.commit()
                            logger.info(f"✅ Inserted {count:,} products... (skipped {skipped:,})")
                    
                    except Exception as e:
                        skipped += 1
                        continue
                
                # Final commit
                conn.commit()
        
        logger.info(f"\n{'='*50}")
        logger.info(f"✅ SYNC COMPLETE!")
        logger.info(f"{'='*50}")
        logger.info(f"Inserted: {count:,} products")
        logger.info(f"Skipped: {skipped:,}")
        logger.info(f"Database: 51.75.125.181:3306/DB_PBH")
        logger.info(f"Table: OFF")
        logger.info(f"{'='*50}")
        
    except Exception as e:
        logger.error(f"❌ Sync failed: {e}")

def safe_float(value):
    """Safely convert to float"""
    try:
        return float(value) if value is not None else None
    except (ValueError, TypeError):
        return None

if __name__ == "__main__":
    import sys
    
    limit = 5000
    
    if len(sys.argv) > 1:
        try:
            limit = int(sys.argv[1])
        except ValueError:
            pass
    
    # Create the OFF table
    create_off_table()
    
    # Sync the data
    sync_openfoodfacts(limit)