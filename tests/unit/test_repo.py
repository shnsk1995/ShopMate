"""Repository contract. Every backend must pass these; Postgres is added to BACKENDS in the next phase."""
import time

import pytest

from common.errors import ToolError
from common.repo import JsonRepo
from common.repo_pg import PostgresRepo


@pytest.fixture(params=["json", "postgres"])
def r(request):
    if request.param == "json":
        return JsonRepo()
    return PostgresRepo(request.getfixturevalue("pg_clean"))


def order(cid, oid, items, status="processing"):
    total = sum(i["price"] * i["quantity"] for i in items)
    return {"order_id": oid, "customer_id": cid, "items": items, "subtotal": total, "shipping": 0.0, "total": total,
            "status": status, "address": "1 Main St", "placed_at": time.time(), "estimated_delivery": "2030-01-01", "tracking": None}


def line(p, size, qty=1):
    return {"product_id": p["product_id"], "name": p["name"], "size": size, "price": p["price"], "quantity": qty}


def test_catalog_lookup_and_search(r):
    assert len(r.search("", None, None, 20)) == 20 and r.product("P-9999") is None
    p = r.product("P-1001")
    assert p["inventory"] and r.search("boot", None, None, 5)
    assert all(x["price"] <= 100 for x in r.search("boot", 100, None, 5))
    assert all(x["category"] == "boots" for x in r.search("", None, "boots", 20))


def test_commit_order_decrements_stock_and_empties_cart(r):
    p = r.product("P-1001")
    size = next(k for k, v in p["inventory"].items() if v >= 2)
    before = p["inventory"][size]
    cart = r.cart("C-a")
    cart["items"] = [line(p, size)]
    r.save_cart(cart)
    r.commit_order(order("C-a", "O-T1", [line(p, size)]))
    assert r.product("P-1001")["inventory"][size] == before - 1
    assert r.cart("C-a")["items"] == []
    assert [o["order_id"] for o in r.orders("C-a")] == ["O-T1"]


def test_commit_order_refuses_to_oversell_and_changes_nothing(r):
    p = r.product("P-1001")
    size = next(k for k, v in p["inventory"].items() if v)
    qty = p["inventory"][size] + 1
    with pytest.raises(ToolError) as e:
        r.commit_order(order("C-a", "O-T2", [line(p, size, qty)]))
    assert e.value.code == "OUT_OF_STOCK"
    assert r.product("P-1001")["inventory"][size] == qty - 1 and r.orders("C-a") == []


def test_customers_only_see_their_own_data(r):
    p = r.product("P-1001")
    size = next(k for k, v in p["inventory"].items() if v)
    r.save_order(order("C-a", "O-T3", [line(p, size)], "delivered"))
    r.add_rma({"rma_id": "R-1", "order_id": "O-T3", "customer_id": "C-a", "reason": "x", "status": "label_issued", "refund_amount": 1})
    r.add_refund({"refund_id": "F-1", "order_id": "O-T3", "customer_id": "C-a", "amount": 5.0, "reason": "x", "status": "approved"})
    assert r.orders("C-b") == [] and r.rma_for("C-b", "O-T3") is None and r.refunded_total("C-b", "O-T3") == 0
    assert r.rma_for("C-a", "O-T3")["rma_id"] == "R-1" and r.refunded_total("C-a", "O-T3") == 5.0


def test_orders_newest_first(r):
    p = r.product("P-1001")
    size = next(k for k, v in p["inventory"].items() if v)
    for n, t in enumerate((100, 300, 200)):
        o = order("C-a", f"O-N{n}", [line(p, size)])
        o["placed_at"] = t
        r.save_order(o)
    assert [o["order_id"] for o in r.orders("C-a")] == ["O-N1", "O-N2", "O-N0"]


def test_demo_picks(r):
    first, second = r.demo_picks()
    assert first["category"] in ("boots", "shoes") and list(second["inventory"]) == ["One size"] and first != second


def test_cart_roundtrip_keeps_lines_and_total(r):
    p = r.product("P-1001")
    size = next(k for k, v in p["inventory"].items() if v)
    cart = r.cart("C-a")
    cart["items"] = [line(p, size, 2)]
    cart["total"] = round(p["price"] * 2, 2)
    r.save_cart(cart)
    got = r.cart("C-a")
    assert got["items"][0]["quantity"] == 2 and got["total"] == round(p["price"] * 2, 2) and r.cart("C-b")["items"] == []


def test_last_item_is_sold_exactly_once_under_concurrency(r):
    """Two shoppers check out the last pair at the same moment: one wins, the other gets OUT_OF_STOCK."""
    import threading

    p = r.product("P-1001")
    size = next(k for k, v in p["inventory"].items() if v)
    for _ in range(p["inventory"][size] - 1):  # drain down to one
        r.commit_order(order("C-drain", f"O-D{_}", [line(p, size)]))
    results = []

    def buy(cid):
        try:
            r.commit_order(order(cid, f"O-X-{cid}", [line(p, size)]))
            results.append("ok")
        except ToolError as e:
            results.append(e.code)

    ts = [threading.Thread(target=buy, args=(c,)) for c in ("C-one", "C-two")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    if isinstance(r, JsonRepo):
        pytest.xfail("JsonRepo is not atomic across threads; Postgres is - that is the point of the move")
    assert sorted(results) == ["OUT_OF_STOCK", "ok"] and r.product("P-1001")["inventory"][size] == 0


def test_hybrid_search_ranks_by_meaning_and_falls_back_to_keywords(pg_clean, monkeypatch):
    """A product whose vector is nearest the query vector is found even when no word matches; with no vector, keywords decide."""
    import common.repo_pg as rp
    from common.embeddings import DIMENSIONS, vector_literal

    target = "P-1005"
    vec = [0.0] * DIMENSIONS
    vec[0] = 1.0
    pg_clean.execute("UPDATE products SET embedding = CAST(:v AS vector) WHERE product_id = :id", v=vector_literal(vec), id=target)
    repo = PostgresRepo(pg_clean)
    monkeypatch.setattr(rp, "embed_query", lambda q: tuple(vec))
    assert repo.search("zzzz-no-such-word", None, None, 3)[0]["product_id"] == target  # semantic only
    assert repo.search("zzzz-no-such-word", 0.01, None, 3) == []                       # filters still apply
    monkeypatch.setattr(rp, "embed_query", lambda q: None)
    assert repo.search("zzzz-no-such-word", None, None, 3) == []                       # embedding unavailable -> keyword only
    assert repo.search("boot", None, None, 3)
