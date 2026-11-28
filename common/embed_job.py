"""Embed products that have no vector yet. Used by scripts/embed_catalog.py and by the deploy-time setup Lambda."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from common.db import Db
from common.embeddings import embed, product_text, vector_literal
from common.log import log


def embed_missing(db: Db, everything: bool = False, workers: int = 3, budget_seconds: float | None = None) -> tuple[int, int]:
    """Returns (embedded, attempted). Stops starting new work after budget_seconds (Lambda time limit)."""
    where = "" if everything else "WHERE embedding IS NULL"
    rows = db.execute(f"SELECT product_id, name, brand, category, color, description FROM products {where} ORDER BY product_id").rows
    deadline = time.time() + budget_seconds if budget_seconds else None

    def one(r):
        if deadline and time.time() > deadline:
            return None
        return embed(product_text(r))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        vecs = list(pool.map(one, rows))
    ok = 0
    for r, v in zip(rows, vecs, strict=True):
        if v:
            db.execute("UPDATE products SET embedding = CAST(:v AS vector) WHERE product_id = :id", v=vector_literal(v), id=r["product_id"])
            ok += 1
    log("embed_missing", None, embedded=ok, attempted=len(rows))
    return ok, len(rows)
