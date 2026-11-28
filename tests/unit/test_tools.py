import threading

from tools.handlers import call_tool as c

CUST = "C-test1"


def err(r):
    return r.get("error", {}).get("code")


def test_search_filters_price_and_waterproof():
    r = c("search_products", {"query": "waterproof hiking boots", "max_price": 100})["products"]
    assert r and all(p["price"] <= 100 and p["waterproof"] for p in r)


def test_search_limit_is_clamped():
    assert len(c("search_products", {"query": "", "limit": 9999})["products"]) <= 20


def test_get_product_rejects_bad_id_and_unknown():
    assert err(c("get_product", {"product_id": "x; drop"})) == "INVALID_INPUT"
    assert err(c("get_product", {"product_id": "P-9999"})) == "NOT_FOUND"


def test_cart_requires_size_and_accepts_size_text():
    assert err(c("add_to_cart", {"customer_id": CUST, "product_id": "P-1001"})) == "INVALID_INPUT"
    r = c("add_to_cart", {"customer_id": CUST, "product_id": "P-1001", "size": "size 10"})
    assert r["cart"]["items"][0]["size"] == "10"


def test_quantity_bounds():
    for q in (0, -1, 11, "abc"):
        assert err(c("add_to_cart", {"customer_id": CUST, "product_id": "P-1001", "size": "10", "quantity": q})) == "INVALID_INPUT"


def test_checkout_needs_explicit_confirmation():
    c("add_to_cart", {"customer_id": CUST, "product_id": "P-1001", "size": "10"})
    assert err(c("place_order", {"customer_id": CUST, "confirmed": False})) == "NOT_CONFIRMED"
    assert err(c("place_order", {"customer_id": CUST, "confirmed": "true"})) == "NOT_CONFIRMED"  # truthy string is not consent
    o = c("place_order", {"customer_id": CUST, "confirmed": True})["order"]
    assert o["status"] == "processing" and o["total"] == 89.99
    assert err(c("place_order", {"customer_id": CUST, "confirmed": True})) == "EMPTY_CART"  # cart cleared


def test_double_submit_creates_one_order():
    c("add_to_cart", {"customer_id": CUST, "product_id": "P-1001", "size": "10"})
    results = []
    ts = [threading.Thread(target=lambda: results.append(c("place_order", {"customer_id": CUST, "confirmed": True}))) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum("order" in r for r in results) == 1


def test_stock_is_decremented_and_enforced():
    before = c("check_inventory", {"product_id": "P-1001", "size": "10"})["quantity"]
    c("add_to_cart", {"customer_id": CUST, "product_id": "P-1001", "size": "10"})
    c("place_order", {"customer_id": CUST, "confirmed": True})
    assert c("check_inventory", {"product_id": "P-1001", "size": "10"})["quantity"] == before - 1


def test_customers_cannot_see_each_others_orders():
    a, b = "C-alice", "C-bob"
    c("add_to_cart", {"customer_id": a, "product_id": "P-1001", "size": "10"})
    oid = c("place_order", {"customer_id": a, "confirmed": True})["order"]["order_id"]
    assert err(c("get_order", {"customer_id": b, "order_id": oid})) == "NOT_FOUND"
    assert err(c("cancel_order", {"customer_id": b, "order_id": oid})) == "NOT_FOUND"
    assert err(c("update_address", {"customer_id": b, "order_id": oid, "address": "1 Main St, Austin TX 78701"})) == "NOT_FOUND"


def test_cancel_only_while_processing_and_address_rules():
    c("add_to_cart", {"customer_id": CUST, "product_id": "P-1001", "size": "10"})
    oid = c("place_order", {"customer_id": CUST, "confirmed": True})["order"]["order_id"]
    assert err(c("update_address", {"customer_id": CUST, "order_id": oid, "address": "nowhere"})) == "INVALID_INPUT"
    assert "order" in c("update_address", {"customer_id": CUST, "order_id": oid, "address": "500 Pine St, Denver, CO 80202"})
    assert c("cancel_order", {"customer_id": CUST, "order_id": oid})["order"]["status"] == "cancelled"
    assert err(c("cancel_order", {"customer_id": CUST, "order_id": oid})) == "NOT_CANCELLABLE"


def test_demo_history_enables_shipping_and_returns():
    orders = c("list_orders", {"customer_id": CUST})["orders"]
    assert {o["status"] for o in orders} == {"delivered", "processing"}
    delivered = next(o for o in orders if o["status"] == "delivered")["order_id"]
    processing = next(o for o in orders if o["status"] == "processing")["order_id"]
    assert err(c("create_rma", {"customer_id": CUST, "order_id": processing, "reason": "x"})) == "NOT_RETURNABLE"
    r1 = c("create_rma", {"customer_id": CUST, "order_id": delivered, "reason": "doesn't fit"})["rma"]
    assert c("create_rma", {"customer_id": CUST, "order_id": delivered, "reason": "again"})["rma"]["rma_id"] == r1["rma_id"]


def test_bad_customer_ids_and_unknown_tools_never_raise():
    assert err(c("get_cart", {"customer_id": "../etc"})) == "INVALID_INPUT"
    assert err(c("nope", {})) == "UNKNOWN_TOOL"
    assert err(c("get_cart", {})) == "INVALID_INPUT"  # missing arg is an error result, not an exception
