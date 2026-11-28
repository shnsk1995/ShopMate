"""PostgresRepo: the Repository on Aurora/Postgres. Same behaviour as JsonRepo (tests/unit/test_repo.py runs both).

The database enforces what JsonRepo can only approximate: stock can't go negative (CHECK), checkout is one
transaction, one return per order (UNIQUE). Every customer-data query filters on customer_id.
"""
from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime

from common.db import Db, Tx, db
from common.embeddings import embed_query, vector_literal
from common.errors import ToolError
from common.repo import STOPWORDS, empty_cart

CANDIDATES = 50          # per ranking (keyword, semantic) before fusion
VEC_WEIGHT = float(os.environ.get("SEARCH_VECTOR_WEIGHT", 3.0))  # how much a semantic rank counts vs a keyword rank
MAX_DISTANCE = float(os.environ.get("SEARCH_MAX_DISTANCE", 0.88))  # cosine distance cutoff; tuned with scripts/eval_search.py
_PRODUCT_COLS = """p.product_id, p.name, p.brand, p.category, CAST(p.price AS float8) AS price, p.waterproof, p.description,
    p.color, p.image, CAST(p.source AS text) AS source,
    CAST((SELECT json_agg(json_build_array(s.size, s.qty) ORDER BY s.pos) FROM product_stock s
          WHERE s.product_id = p.product_id) AS text) AS inventory"""


def _product(row: dict) -> dict:
    p = dict(row)
    p["inventory"] = {size: qty for size, qty in json.loads(p["inventory"] or "[]")}
    p["source"] = json.loads(p["source"] or "{}")
    return {k: v for k, v in p.items() if v is not None or k in ("color", "image")}


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat()


class PostgresRepo:
    def __init__(self, database: Db | None = None) -> None:
        self._db = database

    @property
    def db(self) -> Db:
        return self._db or db()

    # ---------------------------------------------------------- catalogue
    def product(self, product_id: str) -> dict | None:
        rows = self.db.execute(f"SELECT {_PRODUCT_COLS} FROM products p WHERE p.product_id = :id", id=product_id).rows
        return _product(rows[0]) if rows else None

    def search(self, query: str, max_price: float | None, category: str | None, limit: int) -> list[dict]:
        """Hybrid search: keyword matches and semantic (embedding) neighbours, merged with reciprocal-rank fusion.
        Falls back to keyword-only when there is no query text or the embedding call fails."""
        terms = [t.rstrip("s") for t in query.lower().replace(",", " ").split() if t not in STOPWORDS]
        params: dict = {"limit": limit}
        head = "lower(p.name || ' ' || p.brand || ' ' || p.category)"
        hay = "lower(p.name || ' ' || p.brand || ' ' || p.category || ' ' || p.description || CASE WHEN p.waterproof THEN ' waterproof' ELSE '' END)"
        score, kw_any, filters = [], [], ["TRUE"]
        for i, t in enumerate(terms):
            params[f"t{i}"] = "\\m" + re.escape(t)  # word-start match: "hot" must not match "photo"
            score.append(f"(CASE WHEN {hay} ~* :t{i} THEN 1 ELSE 0 END + CASE WHEN {head} ~* :t{i} THEN 1 ELSE 0 END)")
            kw_any.append(f"{hay} ~* :t{i}")
        if max_price is not None:
            filters.append("p.price <= CAST(:max_price AS numeric)")
            params["max_price"] = float(max_price)
        if category:
            filters.append("p.category = :category")
            params["category"] = category
        flt = " AND ".join(filters)
        kw_score = " + ".join(score) or "0"
        qvec = embed_query(" ".join(query.split())) if terms else None
        if qvec is None:  # keyword only
            where = flt + (" AND (" + " OR ".join(kw_any) + ")" if kw_any else "")
            order = f"({kw_score}) DESC, " if score else ""
            rows = self.db.execute(f"SELECT {_PRODUCT_COLS} FROM products p WHERE {where} ORDER BY {order}p.price ASC, p.product_id LIMIT :limit",
                                   **params).rows
            return [_product(r) for r in rows]
        params["q"], params["maxd"] = vector_literal(qvec), MAX_DISTANCE
        rows = self.db.execute(
            f"""WITH kw AS (
                  SELECT product_id, row_number() OVER (ORDER BY sc DESC, price ASC, product_id) AS r FROM (
                    SELECT p.product_id, p.price, ({kw_score}) AS sc FROM products p
                    WHERE {flt} AND ({' OR '.join(kw_any)}) ORDER BY sc DESC, p.price ASC LIMIT {CANDIDATES}) k),
                vec AS (
                  SELECT product_id, row_number() OVER (ORDER BY d, product_id) AS r FROM (
                    SELECT p.product_id, p.embedding <=> CAST(:q AS vector) AS d FROM products p
                    WHERE {flt} AND p.embedding IS NOT NULL ORDER BY d LIMIT {CANDIDATES}) v
                  WHERE d < :maxd)
                SELECT {_PRODUCT_COLS} FROM products p
                LEFT JOIN kw ON kw.product_id = p.product_id LEFT JOIN vec ON vec.product_id = p.product_id
                WHERE kw.r IS NOT NULL OR vec.r IS NOT NULL
                ORDER BY COALESCE(1.0 / (60 + kw.r), 0) + COALESCE({VEC_WEIGHT} / (60 + vec.r), 0) DESC, p.price ASC, p.product_id
                LIMIT :limit""", **params).rows
        return [_product(r) for r in rows]

    def demo_picks(self) -> tuple[dict, dict]:
        first = self.db.execute(f"SELECT {_PRODUCT_COLS} FROM products p WHERE p.category IN ('boots','shoes') ORDER BY p.product_id LIMIT 1").rows
        if not first:
            first = self.db.execute(f"SELECT {_PRODUCT_COLS} FROM products p ORDER BY p.product_id LIMIT 1").rows
        second = self.db.execute(
            f"""SELECT {_PRODUCT_COLS} FROM products p WHERE p.product_id <> :first AND
                (SELECT count(*) FROM product_stock s WHERE s.product_id = p.product_id AND s.size = 'One size') = 1
                AND (SELECT count(*) FROM product_stock s WHERE s.product_id = p.product_id) = 1
                ORDER BY p.product_id LIMIT 1""", first=first[0]["product_id"]).rows
        return _product(first[0]), _product(second[0])

    # ---------------------------------------------------------- carts
    def cart(self, customer_id: str) -> dict:
        rows = self.db.execute(
            """SELECT i.product_id, p.name, i.size, CAST(p.price AS float8) AS price, i.quantity
               FROM cart_items i JOIN products p USING (product_id)
               WHERE i.customer_id = :c ORDER BY p.product_id, i.size""", c=customer_id).rows
        cart = empty_cart(customer_id)
        cart["items"] = rows
        cart["total"] = round(sum(r["price"] * r["quantity"] for r in rows), 2)
        return cart

    def save_cart(self, cart: dict) -> None:
        c = cart["customer_id"]
        with self.db.tx() as t:
            t.execute("INSERT INTO carts (customer_id) VALUES (:c) ON CONFLICT (customer_id) DO UPDATE SET updated_at = now()", c=c)
            t.execute("DELETE FROM cart_items WHERE customer_id = :c", c=c)
            for i in cart["items"]:
                t.execute("INSERT INTO cart_items (customer_id, product_id, size, quantity) VALUES (:c, :p, :s, :q)",
                          c=c, p=i["product_id"], s=i["size"], q=i["quantity"])

    # ---------------------------------------------------------- orders
    def orders(self, customer_id: str) -> list[dict]:
        rows = self.db.execute(
            """SELECT order_id, customer_id, status, CAST(subtotal AS float8) AS subtotal, CAST(shipping AS float8) AS shipping,
                      CAST(total AS float8) AS total, address, CAST(EXTRACT(EPOCH FROM placed_at) AS float8) AS placed_at,
                      to_char(estimated_delivery, 'YYYY-MM-DD') AS estimated_delivery, tracking
               FROM orders WHERE customer_id = :c ORDER BY placed_at DESC""", c=customer_id).rows
        if not rows:
            return []
        items = self.db.execute(
            """SELECT i.order_id, i.product_id, i.name, i.size, CAST(i.price AS float8) AS price, i.quantity
               FROM order_items i JOIN orders o USING (order_id) WHERE o.customer_id = :c ORDER BY i.order_id, i.line_no""", c=customer_id).rows
        by_order: dict[str, list] = {}
        for it in items:
            by_order.setdefault(it.pop("order_id"), []).append(it)
        return [o | {"items": by_order.get(o["order_id"], [])} for o in rows]

    def _write_order(self, t: Tx, o: dict) -> None:
        t.execute(
            """INSERT INTO orders (order_id, customer_id, status, subtotal, shipping, total, address, placed_at, estimated_delivery, tracking)
               VALUES (:id, :c, :status, CAST(:sub AS numeric), CAST(:ship AS numeric), CAST(:total AS numeric), :addr,
                       CAST(:placed AS timestamptz), CAST(:eta AS date), :trk)
               ON CONFLICT (order_id) DO UPDATE SET status=EXCLUDED.status, address=EXCLUDED.address, tracking=EXCLUDED.tracking,
                 estimated_delivery=EXCLUDED.estimated_delivery
               WHERE orders.customer_id = EXCLUDED.customer_id""",
            id=o["order_id"], c=o["customer_id"], status=o["status"], sub=o["subtotal"], ship=o["shipping"], total=o["total"],
            addr=o["address"], placed=_iso(o["placed_at"]), eta=o.get("estimated_delivery"), trk=o.get("tracking"))
        if not t.execute("SELECT 1 AS x FROM order_items WHERE order_id = :id", id=o["order_id"]).rows:
            for n, i in enumerate(o["items"], start=1):
                t.execute("INSERT INTO order_items (order_id, line_no, product_id, name, size, price, quantity) "
                          "VALUES (:o, :n, :p, :name, :s, CAST(:price AS numeric), :q)",
                          o=o["order_id"], n=n, p=i["product_id"], name=i["name"], s=i["size"], price=i["price"], q=i["quantity"])

    def save_order(self, order: dict) -> None:
        with self.db.tx() as t:
            self._write_order(t, order)

    def commit_order(self, order: dict) -> None:
        """One transaction: decrement stock (the WHERE guard + CHECK make overselling impossible), insert, empty the cart."""
        with self.db.tx() as t:
            for i in order["items"]:
                r = t.execute("UPDATE product_stock SET qty = qty - :q WHERE product_id = :p AND size = :s AND qty >= :q",
                              q=i["quantity"], p=i["product_id"], s=i["size"])
                if r.rowcount != 1:
                    raise ToolError("OUT_OF_STOCK", f"{i['name']} size {i['size']} is out of stock")
            self._write_order(t, order)
            t.execute("DELETE FROM cart_items WHERE customer_id = :c", c=order["customer_id"])

    # ---------------------------------------------------------- support
    def add_ticket(self, ticket: dict) -> None:
        self.db.execute("INSERT INTO tickets (ticket_id, customer_id, order_id, subject, details, status) VALUES (:id, :c, :o, :s, :d, :st)",
                        id=ticket["ticket_id"], c=ticket["customer_id"], o=ticket.get("order_id"), s=ticket["subject"],
                        d=ticket.get("details", ""), st=ticket.get("status", "open"))

    def rma_for(self, customer_id: str, order_id: str) -> dict | None:
        rows = self.db.execute(
            """SELECT rma_id, order_id, customer_id, reason, status, CAST(refund_amount AS float8) AS refund_amount, return_label
               FROM rmas WHERE customer_id = :c AND order_id = :o""", c=customer_id, o=order_id).rows
        return rows[0] if rows else None

    def add_rma(self, rma: dict) -> None:
        self.db.execute("INSERT INTO rmas (rma_id, order_id, customer_id, reason, status, refund_amount, return_label) "
                        "VALUES (:id, :o, :c, :r, :s, CAST(:amt AS numeric), :lbl) ON CONFLICT (customer_id, order_id) DO NOTHING",
                        id=rma["rma_id"], o=rma["order_id"], c=rma["customer_id"], r=rma["reason"], s=rma["status"],
                        amt=rma["refund_amount"], lbl=rma.get("return_label"))

    def refunded_total(self, customer_id: str, order_id: str) -> float:
        r = self.db.execute("SELECT CAST(COALESCE(SUM(amount), 0) AS float8) AS total FROM refunds WHERE customer_id = :c AND order_id = :o",
                            c=customer_id, o=order_id).rows
        return float(r[0]["total"])

    def add_refund(self, refund: dict) -> None:
        self.db.execute("INSERT INTO refunds (refund_id, order_id, customer_id, amount, reason, status) "
                        "VALUES (:id, :o, :c, CAST(:amt AS numeric), :r, :s)",
                        id=refund["refund_id"], o=refund["order_id"], c=refund["customer_id"], amt=refund["amount"],
                        r=refund["reason"], s=refund["status"])
