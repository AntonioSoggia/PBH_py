import gzip
import json
import requests
from collections import defaultdict

def inspect_openfoodfacts(sample_size: int = 100):
    """
    Inspect the first N products to discover all available fields
    """
    
    url = "https://static.openfoodfacts.org/data/openfoodfacts-products.jsonl.gz"
    headers = {'User-Agent': 'MyFoodApp/1.0 (contact: your-email@example.com)'}
    
    print(f"📥 Downloading sample of {sample_size} products...")
    
    response = requests.get(url, stream=True, headers=headers)
    response.raise_for_status()
    
    # Track all fields and their types
    all_fields = defaultdict(set)
    nutriment_fields = defaultdict(set)
    count = 0
    
    with gzip.open(response.raw, 'rt', encoding='utf-8') as f:
        for line in f:
            if count >= sample_size:
                break
            
            try:
                data = json.loads(line)
                
                # Collect all top-level fields
                for key, value in data.items():
                    if value is not None and value != "" and value != []:
                        all_fields[key].add(type(value).__name__)
                
                # Collect all nutriment fields
                for key, value in data.get('nutriments', {}).items():
                    if value is not None:
                        nutriment_fields[key].add(type(value).__name__)
                
                count += 1
                
            except Exception:
                continue
    
    print(f"\n✅ Inspected {count} products")
    print(f"\n{'='*60}")
    print(f"📊 TOP-LEVEL FIELDS ({len(all_fields)} total):")
    print(f"{'='*60}")
    
    for field, types in sorted(all_fields.items()):
        print(f"  {field}: {types}")
    
    print(f"\n{'='*60}")
    print(f"🧪 NUTRIMENT FIELDS ({len(nutriment_fields)} total):")
    print(f"{'='*60}")
    
    for field, types in sorted(nutriment_fields.items()):
        print(f"  {field}: {types}")
    
    return all_fields, nutriment_fields

if __name__ == "__main__":
    inspect_openfoodfacts(sample_size=500)