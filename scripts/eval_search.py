"""Does semantic search beat keyword search?  A fixed set of shopper phrasings with the categories that count as relevant.

  PYTHONPATH=. REPO_BACKEND=postgres uv run python scripts/eval_search.py [--verbose]

Reports hit@5 (at least one relevant result) and precision@5 for keyword-only vs hybrid. Needs the abo theme loaded and embedded."""
from __future__ import annotations

import os
import sys

os.environ.setdefault("REPO_BACKEND", "postgres")

from common import embeddings  # noqa: E402
from common.repo import repo  # noqa: E402

CASES = [  # (query, relevant categories)
    ("cozy reading chair", {"chairs", "stools", "ottomans", "sofas"}),
    ("something to sit on at my desk", {"chairs", "stools"}),
    ("light for studying at night", {"lamps", "lighting", "light-bulbs"}),
    ("comfortable shoes for walking", {"shoes", "sandals", "boots"}),
    ("gift for a dog lover", {"pets", "pet-food"}),
    ("treats for my cat", {"pets", "pet-food"}),
    ("carry my laptop to work", {"backpacks", "bags", "luggage", "handbags"}),
    ("pack for a weekend trip", {"luggage", "backpacks", "bags"}),
    ("make my living room warmer", {"rugs", "pillows", "decor", "sofas"}),
    ("decorate an empty wall", {"wall-art", "mirrors", "decor"}),
    ("charge my phone", {"cables", "computer-accessories", "audio"}),
    ("something to listen to music", {"audio"}),
    ("protect my phone", {"phone-cases"}),
    ("organize my books and clothes", {"storage", "shelves", "furniture"}),
    ("sleep better at night", {"beds", "pillows", "bed-and-bath", "mattresses"}),
    ("a place to eat dinner", {"tables", "chairs", "kitchen", "furniture"}),
    ("tools for fixing things at home", {"tools", "hardware"}),
    ("healthy supplements", {"vitamins", "health"}),
    ("fresh coffee beans", {"coffee", "grocery"}),
    ("jewelry to wear every day", {"rings", "earrings", "jewelry", "watches"}),
]


def run(semantic: bool, verbose: bool) -> tuple[float, float]:
    os.environ["SEMANTIC_SEARCH"] = "on" if semantic else "off"
    embeddings.embed_query.cache_clear()
    hits, prec = 0, 0.0
    for q, rel in CASES:
        res = repo().search(q, None, None, 5)
        good = sum(p["category"] in rel for p in res)
        hits += good > 0
        prec += good / 5
        if verbose:
            print(f"  {'+' if good else '-'} {q:36} {good}/5  {[p['category'] for p in res]}")
    return hits / len(CASES), prec / len(CASES)


if __name__ == "__main__":
    v = "--verbose" in sys.argv
    for label, sem in (("keyword", False), ("hybrid ", True)):
        if v:
            print(label)
        h, p = run(sem, v)
        print(f"{label}: hit@5 = {h:.0%}   precision@5 = {p:.0%}")
