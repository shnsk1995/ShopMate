"""Build a theme from the Amazon Berkeley Objects (ABO) dataset: a varied, English-language subset.

  uv run python scripts/import_abo.py                       # 2000 products -> data/themes/abo/
  uv run python scripts/import_abo.py --size 1000 --theme mystore --max-per-type 60 --stats

ABO has NO prices, stock or sizes, so those are generated deterministically from the item id
(same id -> same price, every run) and are SYNTHETIC. Everything else is real ABO data.
Dataset: https://amazon-berkeley-objects.s3.amazonaws.com/index.html  (CC BY 4.0, (c) Amazon.com)
Downloads (~100 MB) are cached in .local/abo/. Product photos are NOT copied; cards load them from the ABO bucket.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import shutil
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://amazon-berkeley-objects.s3.amazonaws.com"
CACHE = ROOT / ".local" / "abo"
SHARDS = "0123456789abcdef"
ENGLISH_MARKETS = {"US", "GB", "CA", "AU", "IN", "SG", "AE"}

# ABO product_type -> (our category, price range, size family). Types not listed are skipped.
TYPES: dict[str, tuple[str, tuple[int, int], str]] = {
    "SHOES": ("shoes", (25, 150), "shoe"), "BOOT": ("boots", (45, 220), "shoe"), "SANDAL": ("sandals", (15, 90), "shoe"),
    "SHIRT": ("shirts", (15, 70), "apparel"), "SWEATER": ("sweaters", (25, 110), "apparel"),
    "PANTS": ("pants", (20, 95), "apparel"), "UNDERWEAR": ("underwear", (8, 35), "apparel"),
    "SPORTING_GOODS": ("sports", (12, 180), "one"), "OUTERWEAR": ("jackets", (45, 260), "apparel"),
    "HAT": ("hats", (10, 45), "one"), "BAG": ("bags", (20, 140), "one"), "BACKPACK": ("backpacks", (25, 130), "one"),
    "LUGGAGE": ("luggage", (40, 220), "one"), "WATCH": ("watches", (25, 260), "one"), "JEWELRY": ("jewelry", (12, 150), "one"),
    "SUNGLASSES": ("sunglasses", (12, 120), "one"), "BELT": ("belts", (12, 60), "one"),
    "CHAIR": ("chairs", (60, 380), "one"), "SOFA": ("sofas", (280, 1200), "one"), "TABLE": ("tables", (80, 600), "one"),
    "BED": ("beds", (180, 900), "one"), "DESK": ("desks", (90, 520), "one"), "LAMP": ("lamps", (20, 160), "one"),
    "LIGHT_FIXTURE": ("lighting", (25, 220), "one"), "RUG": ("rugs", (35, 320), "one"), "MATTRESS": ("mattresses", (200, 1100), "one"),
    "HOME_BED_AND_BATH": ("bed-and-bath", (15, 120), "one"), "HOME": ("home", (10, 140), "one"),
    "HOME_FURNITURE_AND_DECOR": ("decor", (15, 190), "one"), "FURNITURE": ("furniture", (60, 700), "one"),
    "CABINET": ("storage", (60, 450), "one"), "BOOKCASE": ("storage", (60, 380), "one"), "OFFICE_PRODUCTS": ("office", (6, 90), "one"),
    "KITCHEN": ("kitchen", (10, 140), "one"), "CELLULAR_PHONE_CASE": ("phone-cases", (8, 30), "one"),
    "HEADPHONES": ("audio", (20, 220), "one"), "SPEAKERS": ("audio", (25, 260), "one"), "ELECTRONIC_CABLE": ("cables", (6, 30), "one"),
    "COMPUTER_ADD_ON": ("computer-accessories", (12, 120), "one"), "CAMERA": ("cameras", (60, 700), "one"),
    "TOYS_AND_GAMES": ("toys", (8, 70), "one"), "BABY_PRODUCT": ("baby", (10, 120), "one"), "PET_SUPPLIES": ("pets", (6, 80), "one"),
    "HEALTH_PERSONAL_CARE": ("health", (6, 60), "one"), "BEAUTY": ("beauty", (6, 60), "one"), "GROCERY": ("grocery", (4, 40), "one"),
    "CLEANING_AGENT": ("cleaning", (4, 30), "one"), "TOOLS": ("tools", (10, 160), "one"), "HARDWARE": ("hardware", (4, 60), "one"),
    "OUTDOOR_LIVING": ("outdoor-living", (20, 380), "one"), "LAWN_AND_GARDEN": ("garden", (10, 120), "one"),
    "HANDBAG": ("handbags", (25, 180), "one"), "WALLET": ("wallets", (12, 80), "one"), "WALL_ART": ("wall-art", (12, 140), "one"),
    "STOOL_SEATING": ("stools", (30, 160), "one"), "OTTOMAN": ("ottomans", (40, 220), "one"), "PILLOW": ("pillows", (10, 60), "one"),
    "LIGHT_BULB": ("light-bulbs", (4, 40), "one"), "SHELF": ("shelves", (20, 180), "one"), "PLANTER": ("planters", (8, 70), "one"),
    "FINERING": ("rings", (30, 400), "one"), "FINEEARRING": ("earrings", (20, 300), "one"), "COFFEE": ("coffee", (6, 35), "one"),
    "HERB": ("herbs-and-spices", (3, 25), "one"), "SUITCASE": ("luggage", (50, 240), "one"), "HOME_MIRROR": ("mirrors", (20, 180), "one"),
    "AUTO_ACCESSORY": ("auto", (8, 90), "one"), "MUSICAL_INSTRUMENTS": ("music", (25, 400), "one"), "BOOKS": ("books", (6, 40), "one"),
    "PET_FOOD": ("pet-food", (8, 70), "one"), "VITAMIN": ("vitamins", (8, 50), "one"), "ART_AND_CRAFT_SUPPLY": ("crafts", (4, 60), "one"),
}
SIZES = {"shoe": ["6", "7", "8", "9", "10", "11", "12"], "apparel": ["S", "M", "L", "XL"], "one": ["One size"]}
POLICY_SRC = ROOT / "data" / "themes" / "outdoor" / "policies"


def fetch(url: str, dest: Path) -> Path:
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"  downloading {url}")
        with urllib.request.urlopen(url) as r, open(dest.with_suffix(".part"), "wb") as f:  # noqa: S310
            shutil.copyfileobj(r, f)
        dest.with_suffix(".part").rename(dest)
    return dest


def en(values: list[dict] | None) -> str:
    """First English value (language_tag en_*), or ''."""
    for v in values or []:
        if str(v.get("language_tag", "")).startswith("en"):
            return str(v.get("value", "")).strip()
    return ""


def h(item_id: str, salt: str = "") -> int:
    return int(hashlib.sha256((item_id + salt).encode()).hexdigest()[:8], 16)


def clean_name(name: str, brand: str) -> str:
    name = re.sub(r"\s+", " ", name).strip(" -,")
    if len(name) > 90:  # long SEO titles: cut at a word boundary
        name = name[:90].rsplit(" ", 1)[0].rstrip(" ,-") + "…"
    return name if not brand or brand.lower() in name.lower() else f"{brand} {name}"


def build(args) -> list[dict]:
    images = {}
    with gzip.open(fetch(f"{BASE}/images/metadata/images.csv.gz", CACHE / "images.csv.gz"), "rt") as f:
        for row in csv.DictReader(f):
            images[row["image_id"]] = row["path"]

    pool: dict[str, list[dict]] = defaultdict(list)
    seen_names: set[str] = set()
    for s in SHARDS:
        path = fetch(f"{BASE}/listings/metadata/listings_{s}.json.gz", CACHE / f"listings_{s}.json.gz")
        with gzip.open(path, "rt") as f:
            for line in f:
                d = json.loads(line)
                ptype = (d.get("product_type") or [{}])[0].get("value")
                if ptype not in TYPES or d.get("country") not in ENGLISH_MARKETS:
                    continue
                name, brand = en(d.get("item_name")), en(d.get("brand"))
                if brand.lower() in {"unknown", "generic", "n/a"}:
                    brand = ""
                if "renewed" in name.lower() or "refurbished" in name.lower():
                    continue
                img = images.get(d.get("main_image_id", ""))
                bullets = [en([b]) for b in d.get("bullet_point", [])]
                bullets = [b for b in bullets if b][:3]
                if len(name) < 12 or not img or not bullets:
                    continue
                key = re.sub(r"\W+", "", name.lower())[:40]  # drop near-duplicate listings
                if key in seen_names:
                    continue
                seen_names.add(key)
                pool[ptype].append({"d": d, "name": name, "brand": brand, "img": img, "bullets": bullets, "ptype": ptype})

    # Stratified pick: round-robin across types (deterministic order) until --size, at most --max-per-type each.
    # Phone cases are 45% of ABO; the cap keeps the catalogue varied.
    for ptype in pool:
        pool[ptype].sort(key=lambda x: h(x["d"]["item_id"]))
    picked, cursor = [], Counter()
    types = sorted(pool, key=lambda t: -len(pool[t]))
    while len(picked) < args.size:
        progressed = False
        for t in types:
            if cursor[t] < min(len(pool[t]), args.max_per_type) and len(picked) < args.size:
                picked.append(pool[t][cursor[t]])
                cursor[t] += 1
                progressed = True
        if not progressed:
            break

    products = []
    for n, x in enumerate(sorted(picked, key=lambda x: (TYPES[x["ptype"]][0], x["d"]["item_id"])), start=1001):
        cat, (lo, hi), fam = TYPES[x["ptype"]]
        iid = x["d"]["item_id"]
        price = round(lo + (hi - lo) * (h(iid, "p") % 1000) / 1000) - 0.01
        text = " ".join(x["bullets"] + [x["name"]]).lower()
        products.append({
            "product_id": f"P-{n}", "brand": x["brand"] or "Unbranded", "name": clean_name(x["name"], x["brand"]),
            "category": cat, "price": max(price, 1.99), "waterproof": "waterproof" in text or "water resistant" in text,
            "description": " ".join(x["bullets"])[:300],
            "color": en(x["d"].get("color")), "image": f"{BASE}/images/small/{x['img']}",
            "source": {"dataset": "amazon-berkeley-objects", "item_id": iid, "market": x["d"].get("country")},
            # SYNTHETIC stock: ~1 in 9 sizes sold out so "out of stock" paths get exercised
            "inventory": {sz: (0 if h(iid, sz) % 9 == 0 else 3 + h(iid, sz) % 9) for sz in SIZES[fam]},
        })
    return products


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", type=int, default=2000)
    ap.add_argument("--max-per-type", type=int, default=60)
    ap.add_argument("--theme", default="abo")
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()
    products = build(args)
    out = ROOT / "data" / "themes" / args.theme
    (out / "policies").mkdir(parents=True, exist_ok=True)
    (out / "products.json").write_text(json.dumps(products, indent=1, ensure_ascii=False))
    for p in POLICY_SRC.glob("*.md"):
        shutil.copy(p, out / "policies" / p.name)
    (out / "ATTRIBUTION.md").write_text(
        "Product names, descriptions, categories and images come from the Amazon Berkeley Objects dataset "
        "(https://amazon-berkeley-objects.s3.amazonaws.com/index.html), (c) Amazon.com, licensed CC BY 4.0.\n"
        "Prices, stock and sizes are synthetic, generated by scripts/import_abo.py.\n")
    cats = Counter(p["category"] for p in products)
    print(f"wrote {len(products)} products in {len(cats)} categories to {out}")
    if args.stats:
        for c, k in cats.most_common():
            print(f"  {c:22} {k}")


if __name__ == "__main__":
    main()
