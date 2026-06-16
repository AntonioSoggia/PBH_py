from sqlalchemy import create_engine, text, inspect
from dotenv import load_dotenv
import os

load_dotenv()
engine = create_engine(os.getenv("MYSQL_URL"), pool_pre_ping=True)

def inspect_product_tables():
    """Inspect all product-related tables"""
    
    inspector = inspect(engine)
    
    product_tables = [
        'tb_products',
        'tb_product_nutriments',
        'tb_product_ingredients',
        'tb_product_images',
        'tb_product_ecoscores',
        'tb_product_nutriscores',
        'tb_product_nutriscore_components',
        'tb_product_ecoscore_by_countries',
        'tb_product_languages',
        'tb_product_tags',
        'tb_product_tags_switch',
        'tb_product_packaging',
        'tb_product_contributors',
        'tb_product_prices',
        'tb_product_points_values',
    ]
    
    for table in product_tables:
        try:
            columns = inspector.get_columns(table)
            fks = inspector.get_foreign_keys(table)
            
            print(f"\n{'='*60}")
            print(f"📋 {table} ({len(columns)} columns)")
            print(f"{'='*60}")
            
            for col in columns:
                nullable = "NULL" if col.get('nullable') else "NOT NULL"
                default = f"DEFAULT {col.get('default')}" if col.get('default') else ""
                print(f"  {col['name']:<35} {str(col['type']):<20} {nullable} {default}")
            
            if fks:
                print(f"\n  FOREIGN KEYS:")
                for fk in fks:
                    print(f"    {fk['constrained_columns']} → {fk['referred_table']}.{fk['referred_columns']}")
            
            # Row count
            with engine.connect() as conn:
                result = conn.execute(text(f"SELECT COUNT(*) FROM `{table}`"))
                count = result.fetchone()[0]
                print(f"\n  Total rows: {count:,}")
                
        except Exception as e:
            print(f"\n❌ Could not inspect {table}: {e}")

if __name__ == "__main__":
    inspect_product_tables()