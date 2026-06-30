from sqlalchemy import text
from db import engine

def show_all_columns():
    with engine.connect() as conn:
        # Get all tables
        tables_result = conn.execute(text("SHOW TABLES"))
        tables = [row[0] for row in tables_result]

        print("\n--- COPY EVERYTHING BELOW THIS LINE ---\n")
        
        for table in tables:
            # Get columns for each table
            cols_result = conn.execute(text(f"SHOW COLUMNS FROM `{table}`"))
            columns = [row[0] for row in cols_result]
            
            print(f"Table: {table}")
            print(f"Columns: {', '.join(columns)}\n")
            
        print("--- COPY EVERYTHING ABOVE THIS LINE ---\n")

if __name__ == "__main__":
    show_all_columns()