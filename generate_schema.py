import gzip
import json
import requests
from collections import defaultdict
from typing import Dict, Set

def get_sqlalchemy_type(python_types: Set[str]) -> str:
    """Convert Python types to SQLAlchemy column types"""
    
    if 'float' in python_types or 'int' in python_types:
        return 'Float'
    elif 'dict' in python_types or 'list' in python_types:
        return 'JSON'
    else:
        return 'Text'

def generate_schema(sample_size: int = 1000):
    """
    Inspect OpenFoodFacts data and generate SQLAlchemy model dynamically
    """
    
    url = "https://static.openfoodfacts.org/data/openfoodfacts-products.jsonl.gz"
    headers = {'User-Agent': 'MyFoodApp/1.0 (contact: your-email@example.com)'}
    
    print(f"📥 Inspecting {sample_size} products to generate schema...")
    
    response = requests.get(url, stream=True, headers=headers)
    response.raise_for_status()
    
    # Track fields and types
    top_level_fields = defaultdict(set)
    nutriment_fields = defaultdict(set)
    count = 0
    
    # Fields to SKIP (too complex, internal, or useless)
    skip_fields = {
        'id', 'code', '_id', '_keywords', 'rev',
        'last_modified_by', 'editors_tags', 'informers_tags',
        'photographers_tags', 'checkers_tags', 'correctors_tags',
        'states_hierarchy', 'misc_tags', 'unknown_nutrients_tags',
        'nutriments',  # handled separately
    }
    
    with gzip.open(response.raw, 'rt', encoding='utf-8') as f:
        for line in f:
            if count >= sample_size:
                break
            
            try:
                data = json.loads(line)
                
                for key, value in data.items():
                    if key in skip_fields:
                        continue
                    if value is not None and value != "" and value != []:
                        top_level_fields[key].add(type(value).__name__)
                
                for key, value in data.get('nutriments', {}).items():
                    if value is not None:
                        nutriment_fields[key].add(type(value).__name__)
                
                count += 1
                
            except Exception:
                continue
    
    print(f"✅ Found {len(top_level_fields)} top-level fields")
    print(f"✅ Found {len(nutriment_fields)} nutriment fields")
    
    # Generate models.py
    generate_models_file(top_level_fields, nutriment_fields)
    
    # Generate sync script
    generate_sync_file(top_level_fields, nutriment_fields)
    
    print(f"\n✅ Generated models.py and sync_database.py!")

def generate_models_file(
    top_level_fields: Dict[str, Set],
    nutriment_fields: Dict[str, Set]
):
    """Generate models.py with all discovered fields"""
    
    lines = [
        "from sqlalchemy import create_engine, Column, String, Float, DateTime, Text, Integer, Boolean, JSON",
        "from sqlalchemy.ext.declarative import declarative_base",
        "from sqlalchemy.orm import sessionmaker",
        "from datetime import datetime",
        "import os",
        "from dotenv import load_dotenv",
        "",
        "load_dotenv()",
        "",
        "DATABASE_URL = os.getenv('DATABASE_URL')",
        "",
        "if not DATABASE_URL:",
        "    raise ValueError('DATABASE_URL not found in .env')",
        "",
        "engine = create_engine(",
        "    DATABASE_URL,",
        "    pool_size=20,",
        "    max_overflow=40,",
        "    pool_pre_ping=True,",
        "    echo=False",
        ")",
        "",
        "SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)",
        "Base = declarative_base()",
        "",
        "",
        "class Product(Base):",
        "    __tablename__ = 'products'",
        "",
        "    # Primary key",
        "    id = Column(Integer, primary_key=True, index=True)",
        "    barcode = Column(String(100), unique=True, index=True, nullable=False)",
        "",
        "    # OpenFoodFacts top-level fields (auto-generated)",
    ]
    
    # Reserved SQLAlchemy names to avoid
    reserved_names = {'metadata', 'query', 'id'}
    
    # Add top-level fields
    for field, types in sorted(top_level_fields.items()):
        # Clean field name
        col_name = field.replace('-', '_').replace('.', '_').lower()
        
        # Skip reserved names
        if col_name in reserved_names:
            col_name = f"off_{col_name}"
        
        # Skip if too long
        if len(col_name) > 60:
            continue
        
        sql_type = get_sqlalchemy_type(types)
        
        if sql_type == 'Text':
            lines.append(f"    {col_name} = Column(Text, nullable=True)  # {field}")
        elif sql_type == 'Float':
            lines.append(f"    {col_name} = Column(Float, nullable=True)  # {field}")
        elif sql_type == 'JSON':
            lines.append(f"    {col_name} = Column(JSON, nullable=True)  # {field}")
    
    lines.append("")
    lines.append("    # Nutriment fields (auto-generated)")
    
    # Add nutriment fields
    for field, types in sorted(nutriment_fields.items()):
        # Clean field name
        col_name = "nutr_" + field.replace('-', '_').replace('.', '_').lower()
        
        # Skip if too long
        if len(col_name) > 60:
            continue
        
        # Skip reserved names
        if col_name in reserved_names:
            continue
        
        sql_type = get_sqlalchemy_type(types)
        
        if sql_type == 'Float':
            lines.append(f"    {col_name} = Column(Float, nullable=True)  # {field}")
        else:
            lines.append(f"    {col_name} = Column(Text, nullable=True)  # {field}")
    
    # Add custom columns
    lines += [
        "",
        "    # YOUR CUSTOM COLUMNS",
        "    our_price = Column(Float, nullable=True)",
        "    currency = Column(String(3), default='USD')",
        "    in_stock = Column(Boolean, default=True)",
        "    warehouse_location = Column(String(100), nullable=True)",
        "    avg_rating = Column(Float, default=0)",
        "    review_count = Column(Integer, default=0)",
        "    our_category = Column(String(200), nullable=True)",
        "",
        "    # Timestamps",
        "    created_at = Column(DateTime, default=datetime.utcnow, index=True)",
        "    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)",
        "    synced_at = Column(DateTime, nullable=True)",
        "",
        "",
        "Base.metadata.create_all(bind=engine)",
        "",
        "",
        "def get_db():",
        "    db = SessionLocal()",
        "    try:",
        "        yield db",
        "    finally:",
        "        db.close()",
    ]
    
    with open('models.py', 'w') as f:
        f.write('\n'.join(lines))
    
    print("✅ Generated models.py")


def generate_sync_file(
    top_level_fields: Dict[str, Set],
    nutriment_fields: Dict[str, Set]
):
    """Generate sync_database.py with correct field mappings"""
    
    reserved_names = {'metadata', 'query', 'id'}
    
    # Build field mapping lines
    field_mappings = []
    
    # Top-level fields
    for field, types in sorted(top_level_fields.items()):
        col_name = field.replace('-', '_').replace('.', '_').lower()
        
        if col_name in reserved_names:
            col_name = f"off_{col_name}"
        
        if len(col_name) > 60:
            continue
        
        sql_type = get_sqlalchemy_type(types)
        
        if sql_type == 'Float':
            field_mappings.append(
                f"                        {col_name}=safe_float(data.get('{field}')),"
            )
        else:
            field_mappings.append(
                f"                        {col_name}=safe_str(data.get('{field}')),"
            )
    
    # Nutriment fields
    for field, types in sorted(nutriment_fields.items()):
        col_name = "nutr_" + field.replace('-', '_').replace('.', '_').lower()
        
        if len(col_name) > 60:
            continue
        
        if col_name in reserved_names:
            continue
        
        field_mappings.append(
            f"                        {col_name}=safe_float(data.get('nutriments', {{}}).get('{field}')),"
        )
    
    # Generate the sync file
    sync_content = f'''import gzip
import json
import logging
import requests
from models import Product, SessionLocal
from sqlalchemy.exc import IntegrityError

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def safe_float(value):
    """Safely convert to float"""
    try:
        return float(value) if value is not None else None
    except (ValueError, TypeError):
        return None


def safe_str(value, max_len: int = None):
    """Safely convert to string"""
    try:
        if value is None:
            return None
        result = str(value)
        if max_len:
            result = result[:max_len]
        return result
    except Exception:
        return None


def sync_openfoodfacts(limit: int = 5000):
    """
    Download and import OpenFoodFacts database
    Schema auto-generated from actual data
    """

    url = "https://world.openfoodfacts.org/data/off-products.jsonl.gz"
    headers = {{"User-Agent": "MyFoodApp/1.0 (contact: your-email@example.com)"}}

    logger.info(f"📥 Downloading OpenFoodFacts database...")
    logger.info(f"📊 Will import {{limit:,}} products...")

    try:
        response = requests.get(url, stream=True, timeout=60, headers=headers)
        response.raise_for_status()
    except Exception as e:
        logger.error(f"❌ Download failed: {{e}}")
        return

    db = SessionLocal()
    batch = []
    batch_size = 500
    count = 0
    skipped = 0

    try:
        with gzip.open(response.raw, "rt", encoding="utf-8") as f:
            for line in f:
                if count >= limit:
                    break

                try:
                    data = json.loads(line)

                    if not data.get("code") or not data.get("product_name"):
                        skipped += 1
                        continue

                    product = Product(
                        barcode=safe_str(data.get("code"), 100),
{chr(10).join(field_mappings)}
                        our_price=None,
                        in_stock=True,
                        avg_rating=0,
                        review_count=0,
                    )

                    batch.append(product)
                    count += 1

                    if len(batch) >= batch_size:
                        try:
                            db.add_all(batch)
                            db.commit()
                            logger.info(f"✅ Inserted {{count:,}} products... (skipped {{skipped:,}})")
                            batch = []
                        except IntegrityError:
                            db.rollback()
                            batch = []

                except Exception as e:
                    skipped += 1
                    continue

        if batch:
            try:
                db.add_all(batch)
                db.commit()
            except IntegrityError:
                db.rollback()

        logger.info(f"\\n{{'='*50}}")
        logger.info(f"✅ SYNC COMPLETE!")
        logger.info(f"Inserted: {{count:,}} products")
        logger.info(f"Skipped: {{skipped:,}}")
        logger.info(f"{{'='*50}}")

    except Exception as e:
        logger.error(f"❌ Sync failed: {{e}}")
    finally:
        db.close()


if __name__ == "__main__":
    import sys
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
    sync_openfoodfacts(limit)
'''
    
    with open('sync_database.py', 'w') as f:
        f.write(sync_content)
    
    print("✅ Generated sync_database.py")


if __name__ == "__main__":
    generate_schema(sample_size=1000)