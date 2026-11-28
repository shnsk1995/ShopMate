"""Deterministic MCP tool implementations. Pure functions: dict in -> dict out.

Failures raise ToolError(code, message, retryable) - matching contracts/tools.json.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
import uuid
from datetime import date, timedelta

from common.errors import ToolError
from common.repo import repo

MAX_QTY = 10
_PRODUCT_ID = re.compile(r"^P-\d{3,6}$")
_ORDER_ID = re.compile(r"^O-[A-Za-z0-9-]{3,24}$")
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _customer_lock(customer_id: str) -> threading.Lock:
    """Serialise cart/checkout per customer inside one process (stops double-click double orders)."""
    with _locks_guard:
        return _locks.setdefault(customer_id, threading.Lock())


def _need(value, name: str, max_len: int = 200) -> str:
    v = (value or "").strip() if isinstance(value, str) else value
    if not v or not isinstance(v, str) or len(v) > max_len:
        raise ToolError("INVALID_INPUT", f"{name} is required (max {max_len} characters)")
    return v


# ---------- catalog ----------
def _product(product_id: str) -> dict | None:
    return repo().product(product_id)


def _public(p: dict) -> dict:
    return {k: v for k, v in p.items() if k != "inventory"} | {"sizes": list(p["inventory"])}


def search_products(query: str = "", max_price: float | None = None, category: str | None = None,
                    limit: int = 5, **_) -> dict:
    limit = max(1, min(int(limit or 5), 20))
    return {"products": [_public(p) for p in repo().search(query or "", max_price, category, limit)]}


def _pid(product_id) -> str:
    pid = _need(product_id, "product_id", 20)
    if not _PRODUCT_ID.match(pid):
        raise ToolError("INVALID_INPUT", f"Bad product_id {pid!r}; expected like P-1001")
    return pid


def get_product(product_id: str, **_) -> dict:
    product_id = _pid(product_id)
    p = _product(product_id)
    if not p:
        raise ToolError("NOT_FOUND", f"No product {product_id}")
    return {"product": _public(p)}


def check_inventory(product_id: str, size: str | None = None, **_) -> dict:
    product_id = _pid(product_id)
    p = _product(product_id)
    if not p:
        raise ToolError("NOT_FOUND", f"No product {product_id}")
    qty = p["inventory"].get(size, 0) if size else sum(p["inventory"].values())
    return {"in_stock": qty > 0, "quantity": qty}


# ---------- cart & orders ----------
def _cart(customer_id: str) -> dict:
    return repo().cart(customer_id)


def _recalc(cart: dict) -> dict:
    cart["total"] = round(sum(i["price"] * i["quantity"] for i in cart["items"]), 2)
    return cart


def add_to_cart(customer_id: str, product_id: str, size: str | None = None, quantity: int = 1, **_) -> dict:
    with _customer_lock(customer_id):
        return _add_to_cart(customer_id, _pid(product_id), size, quantity)


def _add_to_cart(customer_id: str, product_id: str, size: str | None, quantity) -> dict:
    p = _product(product_id)
    if not p:
        raise ToolError("NOT_FOUND", f"No product {product_id}")
    try:
        quantity = int(1 if quantity in (None, "") else quantity)
    except (TypeError, ValueError):
        raise ToolError("INVALID_INPUT", "quantity must be a whole number") from None
    if not 1 <= quantity <= MAX_QTY:
        raise ToolError("INVALID_INPUT", f"quantity must be between 1 and {MAX_QTY}")
    if isinstance(size, str):  # tolerate "size 10", " m ", "xl"
        size = re.sub(r"(?i)^size\s*", "", size.strip())
        size = next((k for k in p["inventory"] if k.lower() == size.lower()), size)
    sizes = list(p["inventory"])
    if size is None and len(sizes) == 1:
        size = sizes[0]
    if size not in p["inventory"]:
        raise ToolError("INVALID_INPUT", f"Size required; available: {', '.join(sizes)}")
    if p["inventory"][size] < quantity:
        raise ToolError("OUT_OF_STOCK", f"{p['name']} size {size} is out of stock")
    cart = _cart(customer_id)
    for i in cart["items"]:
        if i["product_id"] == product_id and i["size"] == size:
            if i["quantity"] + quantity > min(MAX_QTY, p["inventory"][size]):
                raise ToolError("INVALID_INPUT", f"You can have at most {min(MAX_QTY, p['inventory'][size])} of this item in your cart")
            i["quantity"] += quantity
            break
    else:
        cart["items"].append({"product_id": product_id, "name": p["name"], "size": size, "price": p["price"], "quantity": quantity})
    repo().save_cart(_recalc(cart))
    return {"cart": cart}


def get_cart(customer_id: str, **_) -> dict:
    return {"cart": _cart(customer_id)}


def place_order(customer_id: str, confirmed: bool = False, address: str | None = None, **_) -> dict:
    if address is not None:
        address = _need(address, "address", 300)
    with _customer_lock(customer_id):
        return _place_order(customer_id, confirmed is True, address)


def _place_order(customer_id: str, confirmed: bool, address: str | None) -> dict:
    cart = _cart(customer_id)
    if not cart["items"]:
        raise ToolError("EMPTY_CART", "Your cart is empty")
    if not confirmed:
        raise ToolError("NOT_CONFIRMED", "The customer has not confirmed the purchase")
    oid = f"O-{secrets.token_hex(3).upper()}"
    shipping = 0.0 if cart["total"] > 75 else 5.95
    order = {
        "order_id": oid, "customer_id": customer_id, "items": cart["items"], "subtotal": cart["total"],
        "shipping": shipping, "total": round(cart["total"] + shipping, 2), "status": "processing",
        "address": address or _default_address(customer_id), "placed_at": time.time(),
        "estimated_delivery": (date.today() + timedelta(days=5)).isoformat(), "tracking": None,
    }
    repo().commit_order(order)  # atomic: stock check + decrement, insert order, empty cart
    return {"order": order}


def _default_address(customer_id: str) -> str:
    return "123 Trailhead Rd, Boulder, CO 80301"


def _orders_for(customer_id: str) -> list[dict]:
    return repo().orders(customer_id)


def get_order(customer_id: str, order_id: str | None = None, **_) -> dict:
    if order_id and not _ORDER_ID.match(order_id):
        raise ToolError("NOT_FOUND", "No matching order")
    orders = _orders_for(customer_id)
    if order_id:
        orders = [o for o in orders if o["order_id"] == order_id]
    if not orders:
        raise ToolError("NOT_FOUND", "No matching order")
    return {"order": orders[0], "recent_order_ids": [o["order_id"] for o in _orders_for(customer_id)[:5]]}


def list_orders(customer_id: str, limit: int = 10, **_) -> dict:
    """Most recent orders first, with items, so callers can find e.g. 'the boots order'."""
    return {"orders": [{k: o[k] for k in ("order_id", "status", "total", "items", "estimated_delivery")}
                       for o in _orders_for(customer_id)[: int(limit or 10)]]}


def cancel_order(customer_id: str, order_id: str, **_) -> dict:
    o = get_order(customer_id, order_id)["order"]
    if o["status"] != "processing":
        raise ToolError("NOT_CANCELLABLE", f"Order is already {o['status']}")
    o["status"] = "cancelled"
    repo().save_order(o)
    return {"order": o}


# ---------- shipping ----------
def quote_shipping(destination: str | None = None, weight_kg: float | None = None, **_) -> dict:
    return {"options": [
        {"method": "standard", "price": 5.95, "free_over": 75.0, "days": "3-5 business days"},
        {"method": "express", "price": 14.95, "days": "2 business days"},
        {"method": "overnight", "price": 29.95, "days": "next business day (order before 2pm)"},
    ]}


def track_shipment(customer_id: str, order_id: str | None = None, **_) -> dict:
    o = get_order(customer_id, order_id)["order"]
    return {"shipment": {
        "order_id": o["order_id"], "status": o["status"], "carrier": "UPS" if o["tracking"] else None,
        "tracking_number": o["tracking"], "estimated_delivery": o["estimated_delivery"], "address": o["address"],
    }}


def update_address(customer_id: str, order_id: str, address: str, **_) -> dict:
    address = _need(address, "address", 300)
    if len(address) < 10 or not re.search(r"\d", address):
        raise ToolError("INVALID_INPUT", "Please give the full street address including number, city and ZIP")
    o = get_order(customer_id, order_id)["order"]
    if o["status"] != "processing":
        raise ToolError("ALREADY_SHIPPED", f"Order is already {o['status']}; the address can no longer be changed")
    o["address"] = address
    repo().save_order(o)
    return {"order": o}


# ---------- support ----------
def create_ticket(customer_id: str, subject: str, details: str = "", order_id: str | None = None, **_) -> dict:
    subject = _need(subject, "subject", 200)
    details = (details or "")[:2000]
    tid = f"T-{uuid.uuid4().hex[:6].upper()}"
    t = {"ticket_id": tid, "customer_id": customer_id, "subject": subject, "details": details, "order_id": order_id, "status": "open"}
    repo().add_ticket(t)
    return {"ticket": t}


def create_rma(customer_id: str, order_id: str, reason: str, **_) -> dict:
    reason = _need(reason, "reason", 500)
    existing = repo().rma_for(customer_id, order_id)
    if existing:  # idempotent: a retry returns the same return label
        return {"rma": existing}
    o = get_order(customer_id, order_id)["order"]
    if o["status"] not in ("delivered", "shipped"):
        raise ToolError("NOT_RETURNABLE", f"Order is {o['status']}; only delivered orders can be returned")
    rid = f"R-{uuid.uuid4().hex[:6].upper()}"
    r = {"rma_id": rid, "order_id": order_id, "customer_id": customer_id, "reason": reason, "status": "label_issued",
         "refund_amount": o["total"], "return_label": f"https://returns.example.com/label/{rid}"}
    repo().add_rma(r)
    return {"rma": r}


def request_refund(customer_id: str, order_id: str, amount: float, reason: str, **_) -> dict:
    """Refund money to the customer's original payment method. The size LIMIT is not enforced here:
    it is a business rule owned by AgentCore Policy at the Gateway (see infra/stacks/tools_stack.py)."""
    reason = _need(reason, "reason", 500)
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        raise ToolError("INVALID_INPUT", "amount must be a number") from None
    if amount <= 0:
        raise ToolError("INVALID_INPUT", "amount must be greater than zero")
    o = get_order(customer_id, order_id)["order"]
    if o["status"] not in ("delivered", "shipped"):
        raise ToolError("NOT_RETURNABLE", f"Order is {o['status']}; only delivered orders can be refunded")
    already = repo().refunded_total(customer_id, order_id)
    if amount + already > o["total"]:
        raise ToolError("INVALID_INPUT", f"Refund exceeds the order total (${o['total']:.2f}, already refunded ${already:.2f})")
    rid = f"F-{uuid.uuid4().hex[:6].upper()}"
    r = {"refund_id": rid, "order_id": order_id, "customer_id": customer_id, "amount": amount, "reason": reason, "status": "approved"}
    repo().add_refund(r)
    return {"refund": r}


# ---------- demo history ----------
def _tag(customer_id: str) -> str:
    """Per-customer suffix for demo order ids (a full hash, so two customers can never collide on the order id)."""
    return hashlib.sha1(customer_id.encode()).hexdigest()[:10].upper()


def ensure_demo_history(customer_id: str) -> None:
    """New customers get two past orders so shipping/return conversations work."""
    if _orders_for(customer_id):
        return
    now = time.time()
    first, second = repo().demo_picks()  # a returnable past purchase and a one-size item still "processing"
    size1 = next((k for k, v in first["inventory"].items() if v), next(iter(first["inventory"])))
    boots = _public(first)
    repo().save_order({
        "order_id": f"O-4001-{_tag(customer_id)}", "customer_id": customer_id, "status": "delivered",
        "items": [{"product_id": first["product_id"], "name": boots["name"], "size": size1, "price": boots["price"], "quantity": 1}],
        "subtotal": boots["price"], "shipping": 0.0, "total": boots["price"], "address": _default_address(customer_id),
        "placed_at": now - 20 * 86400, "estimated_delivery": (date.today() - timedelta(days=12)).isoformat(), "tracking": "1Z999AA10123456784"})
    repo().save_order({
        "order_id": f"O-4002-{_tag(customer_id)}", "customer_id": customer_id, "status": "processing",
        "items": [{"product_id": second["product_id"], "name": second["name"], "size": "One size", "price": second["price"], "quantity": 1}],
        "subtotal": second["price"], "shipping": 0.0 if second["price"] > 75 else 5.95, "total": second["price"] + (0.0 if second["price"] > 75 else 5.95),
        "address": _default_address(customer_id),
        "placed_at": now - 1 * 86400, "estimated_delivery": (date.today() + timedelta(days=4)).isoformat(), "tracking": None})


TOOLS = {f.__name__: f for f in (
    search_products, get_product, check_inventory, add_to_cart, get_cart, place_order, get_order,
    list_orders, cancel_order, quote_shipping, track_shipment, update_address, create_ticket, create_rma,
    request_refund)}


def call_tool(name: str, args: dict) -> dict:
    """Uniform entry used by Lambda and local runs. Never raises; returns contract-shaped result."""
    if name not in TOOLS:
        return {"error": {"code": "UNKNOWN_TOOL", "retryable": False}}
    try:
        if "customer_id" in args:
            if not isinstance(args["customer_id"], str) or not re.match(r"^C-[A-Za-z0-9-]{1,40}$", args["customer_id"]):
                return {"error": {"code": "INVALID_INPUT", "message": "bad customer_id", "retryable": False}}
            ensure_demo_history(args["customer_id"])
        return TOOLS[name](**args)
    except ToolError as e:
        return {"error": {"code": e.code, "message": e.message, "retryable": e.retryable}}
    except (TypeError, ValueError) as e:
        return {"error": {"code": "INVALID_INPUT", "message": str(e), "retryable": False}}
    except Exception as e:  # never leak a stack trace to the model
        print(f"[tool:{name}] unexpected {type(e).__name__}: {e}")
        return {"error": {"code": "INTERNAL", "message": "internal error", "retryable": True}}
