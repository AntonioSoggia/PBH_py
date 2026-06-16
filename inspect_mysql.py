from sqlalchemy import create_engine, text, inspect
from dotenv import load_dotenv
import os

load_dotenv()

MYSQL_URL = os.getenv("MYSQL_URL")
engine = create_engine(MYSQL_URL, pool_pre_ping=True)

def inspect_database():
    """
    Read everything about the existing MySQL database structure
    WITHOUT modifying anything
    """
    
    inspector = inspect(engine)
    
    print("\n" + "="*60)
    print("📊 ALL TABLES IN DATABASE:")
    print("="*60)
    
    # List all tables
    tables = inspector.get_table_names()
    for table in tables:
        print(f"  📋 {table}")
    
    print("\n" + "="*60)
    print("🔍 DETAILED STRUCTURE OF EACH TABLE:")
    print("="*60)
    
    for table in tables:
        print(f"\n📋 TABLE: {table}")
        print("-"*40)
        
        # Get columns
        columns = inspector.get_columns(table)
        print(f"  COLUMNS ({len(columns)} total):")
        for col in columns:
            nullable = "NULL" if col.get('nullable') else "NOT NULL"
            default = f"DEFAULT {col.get('default')}" if col.get('default') else ""
            print(f"    - {col['name']}: {col['type']} {nullable} {default}")
        
        # Get primary keys
        pk = inspector.get_pk_constraint(table)
        if pk['constrained_columns']:
            print(f"\n  PRIMARY KEY: {pk['constrained_columns']}")
        
        # Get indexes
        indexes = inspector.get_indexes(table)
        if indexes:
            print(f"\n  INDEXES:")
            for idx in indexes:
                print(f"    - {idx['name']}: {idx['column_names']} (unique: {idx.get('unique', False)})")
        
        # Get foreign keys
        foreign_keys = inspector.get_foreign_keys(table)
        if foreign_keys:
            print(f"\n  FOREIGN KEYS:")
            for fk in foreign_keys:
                print(f"    - {fk['constrained_columns']} → {fk['referred_table']}.{fk['referred_columns']}")
        
        # Get sample data (first 3 rows)
        try:
            with engine.connect() as conn:
                result = conn.execute(text(f"SELECT * FROM `{table}` LIMIT 3"))
                rows = result.fetchall()
                if rows:
                    print(f"\n  SAMPLE DATA (first 3 rows):")
                    for row in rows:
                        print(f"    {dict(row._mapping)}")
                else:
                    print(f"\n  SAMPLE DATA: (empty table)")
        except Exception as e:
            print(f"\n  SAMPLE DATA: Could not read - {e}")
        
        print("-"*40)
    
    print("\n" + "="*60)
    print("✅ Inspection complete! No data was modified.")
    print("="*60)

def inspect_off_table():
    """
    Focus specifically on the OFF table
    and show exactly what columns exist
    """
    
    print("\n" + "="*60)
    print("🍎 OFF TABLE DEEP INSPECTION:")
    print("="*60)
    
    inspector = inspect(engine)
    
    try:
        columns = inspector.get_columns('OFF')
    except Exception:
        try:
            # Try lowercase
            columns = inspector.get_columns('off')
        except Exception as e:
            print(f"❌ OFF table not found: {e}")
            print("Available tables:")
            for t in inspector.get_table_names():
                print(f"  - {t}")
            return
    
    print(f"\n  Found {len(columns)} columns:")
    print(f"\n  {'Column Name':<30} {'Type':<20} {'Nullable':<10} {'Default'}")
    print(f"  {'-'*30} {'-'*20} {'-'*10} {'-'*20}")
    
    for col in columns:
        name = col['name']
        col_type = str(col['type'])
        nullable = "YES" if col.get('nullable') else "NO"
        default = str(col.get('default', '')) or ''
        print(f"  {name:<30} {col_type:<20} {nullable:<10} {default}")
    
    # Row count
    with engine.connect() as conn:
        result = conn.execute(text("SELECT COUNT(*) FROM `OFF`"))
        count = result.fetchone()[0]
        print(f"\n  Total rows: {count:,}")
    
    # Generate Python mapping
    print("\n" + "="*60)
    print("🐍 AUTO-GENERATED PYTHON MAPPING:")
    print("="*60)
    print("\n  Copy this into your push_to_mysql.py:\n")
    
    print("  product = {")
    for col in columns:
        name = col['name']
        if name in ('id', 'created_at', 'updated_at'):
            continue
        print(f'      "{name}": None,  # {col["type"]}')
    print("  }")

if __name__ == "__main__":
    print("Choose inspection mode:")
    print("1. Inspect ALL tables")
    print("2. Inspect OFF table only")
    
    choice = input("\nEnter 1 or 2: ").strip()
    
    if choice == "1":
        inspect_database()
    elif choice == "2":
        inspect_off_table()
    else:
        print("Invalid choice. Running full inspection...")
        inspect_database()