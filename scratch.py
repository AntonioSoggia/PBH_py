import gzip, json, requests

url     = "https://world.openfoodfacts.org/data/openfoodfacts-products.jsonl.gz"
headers = {"User-Agent": "PBH-ETL/1.0 (ichthys.group)"}

response = requests.get(url, stream=True, headers=headers, timeout=60)
with gzip.open(response.raw, "rt", encoding="utf-8") as f:
    for line in f:
        p = json.loads(line)
        imgs = p.get("images", {})
        if imgs and isinstance(imgs, dict):
            print(f"code: {p.get('code')}")
            print(json.dumps(imgs, indent=2)[:3000])  # print up to 3000 chars
            break