"""Load a theme's products.json into Postgres. Safe to re-run: catalogue rows are updated, existing STOCK is kept."""
from __future__ import annotations

import json

from common.config import theme_dir
from common.db import Db


def seed_catalog(db: Db, reset_stock: bool = False) -> int:
    products = json.loads((theme_dir() / "products.json").read_text())
    prod_rows = [dict(id=p["product_id"], name=p["name"], brand=p["brand"], cat=p["category"], price=p["price"], wp=bool(p["waterproof"]),
                      descr=p.get("description", ""), color=p.get("color"), image=p.get("image"), source=json.dumps(p.get("source", {})))
                 for p in products]
    stock_rows = [dict(id=p["product_id"], size=size, pos=pos, qty=qty)
                  for p in products for pos, (size, qty) in enumerate(p["inventory"].items())]
    with db.tx() as t:
        t.execute_many(
            """INSERT INTO products (product_id, name, brand, category, price, waterproof, description, color, image, source)
               VALUES (:id, :name, :brand, :cat, CAST(:price AS numeric), :wp, :descr, :color, :image, CAST(:source AS jsonb))
               ON CONFLICT (product_id) DO UPDATE SET name=EXCLUDED.name, brand=EXCLUDED.brand, category=EXCLUDED.category,
                 price=EXCLUDED.price, waterproof=EXCLUDED.waterproof, description=EXCLUDED.description,
                 color=EXCLUDED.color, image=EXCLUDED.image, source=EXCLUDED.source""", prod_rows)
        t.execute_many(
            f"""INSERT INTO product_stock (product_id, size, pos, qty) VALUES (:id, :size, :pos, :qty)
                ON CONFLICT (product_id, size) DO UPDATE SET pos=EXCLUDED.pos{', qty=EXCLUDED.qty' if reset_stock else ''}""", stock_rows)
    return len(products)
