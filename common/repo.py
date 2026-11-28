"""Repository: the ONLY way tools reach persistent data.

Tools hold business rules (validation, shipping fee, who may do what); the repository holds storage and
the operations that must be atomic (checkout). Backends: JsonRepo (local file or DynamoDB key-value store)
today; PostgresRepo (Aurora) behind the same interface in the next phase. Select with REPO_BACKEND.

Every method that touches customer data takes `customer_id` and filters on it, so a backend can never
return another customer's rows.
"""
from __future__ import annotations

import functools
import json
import os
from pathlib import Path
from typing import Protocol

from common.config import theme_dir
from common.errors import ToolError
from common.store import store

STOPWORDS = {"the", "a", "an", "for", "under", "over", "below", "show", "me", "my", "i", "and", "with", "to", "of", "in", "on",
             "is", "it", "that", "this", "some", "something", "any", "find", "want", "need", "looking", "please", "get", "keep", "good"}


class Repository(Protocol):
    # catalogue (read-only) + stock
    def product(self, product_id: str) -> dict | None: ...          # includes live `inventory` {size: qty}
    def demo_picks(self) -> tuple[dict, dict]: ...                  # two catalogue items for a new customer's demo orders
    def search(self, query: str, max_price: float | None, category: str | None, limit: int) -> list[dict]: ...
    # carts
    def cart(self, customer_id: str) -> dict: ...
    def save_cart(self, cart: dict) -> None: ...
    # orders
    def orders(self, customer_id: str) -> list[dict]: ...           # newest first
    def save_order(self, order: dict) -> None: ...
    def commit_order(self, order: dict) -> None: ...                # atomic: stock check+decrement, insert order, clear cart
    # support
    def add_ticket(self, ticket: dict) -> None: ...
    def rma_for(self, customer_id: str, order_id: str) -> dict | None: ...
    def add_rma(self, rma: dict) -> None: ...
    def refunded_total(self, customer_id: str, order_id: str) -> float: ...
    def add_refund(self, refund: dict) -> None: ...


def empty_cart(customer_id: str) -> dict:
    return {"cart_id": f"K-{customer_id}", "customer_id": customer_id, "items": [], "total": 0.0}


@functools.lru_cache(maxsize=4)
def _catalog_file(path: str) -> dict[str, dict]:
    return {p["product_id"]: p for p in json.loads(Path(path).read_text())}


class JsonRepo:
    """Catalogue from the theme's products.json (read once per process); everything else in the key-value store."""

    @staticmethod
    def _catalog() -> dict[str, dict]:
        return _catalog_file(str(theme_dir() / "products.json"))

    def product(self, product_id: str) -> dict | None:
        p = self._catalog().get(product_id)
        if p is None:
            return None
        stock = store().get("stock", product_id)  # only products that have sold carry an override
        return p | {"inventory": stock} if stock else p

    def products(self) -> list[dict]:
        return list(self._catalog().values())

    def demo_picks(self) -> tuple[dict, dict]:
        cat = self.products()
        first = next((p for p in cat if p["category"] in ("boots", "shoes")), cat[0])
        second = next((p for p in cat if list(p["inventory"]) == ["One size"] and p is not first), cat[1])
        return self.product(first["product_id"]), self.product(second["product_id"])

    def search(self, query: str, max_price: float | None, category: str | None, limit: int) -> list[dict]:
        terms = [t.rstrip("s") for t in query.lower().replace(",", " ").split() if t not in STOPWORDS]
        scored = []
        for p in self.products():
            if max_price is not None and p["price"] > max_price:
                continue
            if category and p["category"] != category:
                continue
            head = f'{p["name"]} {p["brand"]} {p["category"]}'.lower()
            hay = f'{head} {p["description"]} {"waterproof" if p["waterproof"] else ""}'.lower()
            # name/category hits count double, so "chair" finds chairs before products that merely mention one
            score = sum((t in hay) + (t in head) for t in terms)
            if terms and score == 0:
                continue
            scored.append((-score, p["price"], p))
        scored.sort(key=lambda x: x[:2])
        return [p for _, _, p in scored[:limit]]

    def cart(self, customer_id: str) -> dict:
        return store().get("cart", customer_id) or empty_cart(customer_id)

    def save_cart(self, cart: dict) -> None:
        store().put("cart", cart["customer_id"], cart)

    def orders(self, customer_id: str) -> list[dict]:
        return sorted((o for o in store().list("order") if o["customer_id"] == customer_id),
                      key=lambda o: o["placed_at"], reverse=True)

    def save_order(self, order: dict) -> None:
        store().put("order", order["order_id"], order)

    def commit_order(self, order: dict) -> None:
        # NOTE: not atomic across processes (read-then-write); the Postgres backend does this in one transaction.
        for i in order["items"]:
            if self.product(i["product_id"])["inventory"].get(i["size"], 0) < i["quantity"]:
                raise ToolError("OUT_OF_STOCK", f"{i['name']} size {i['size']} is out of stock")
        for i in order["items"]:
            inv = dict(self.product(i["product_id"])["inventory"])
            inv[i["size"]] -= i["quantity"]
            store().put("stock", i["product_id"], inv)
        self.save_order(order)
        self.save_cart(empty_cart(order["customer_id"]))

    def add_ticket(self, ticket: dict) -> None:
        store().put("ticket", ticket["ticket_id"], ticket)

    def rma_for(self, customer_id: str, order_id: str) -> dict | None:
        return next((r for r in store().list("rma") if r["order_id"] == order_id and r["customer_id"] == customer_id), None)

    def add_rma(self, rma: dict) -> None:
        store().put("rma", rma["rma_id"], rma)

    def refunded_total(self, customer_id: str, order_id: str) -> float:
        return sum(r["amount"] for r in store().list("refund") if r["order_id"] == order_id and r["customer_id"] == customer_id)

    def add_refund(self, refund: dict) -> None:
        store().put("refund", refund["refund_id"], refund)


_repo: Repository | None = None


def repo() -> Repository:
    global _repo
    if _repo is None:
        backend = os.environ.get("REPO_BACKEND", "json")
        if backend == "postgres":
            from common.repo_pg import PostgresRepo

            _repo = PostgresRepo()
        elif backend == "json":
            _repo = JsonRepo()
        else:
            raise ValueError(f"Unknown REPO_BACKEND {backend!r} (json | postgres)")
    return _repo
