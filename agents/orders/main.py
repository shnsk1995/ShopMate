from agents.common import (
    add_to_cart,
    build_specialist,
    cancel_order,
    get_cart,
    get_order,
    list_orders,
    place_order,
    serve_specialist,
)

NAME = "orders"
factory = build_specialist(
    NAME,
    "Manages the cart, checkout, order cancellation and order history.",
    """You handle cart and orders.
- After add_to_cart, say what was added and the cart total, and ask whether they want to keep shopping or check out. NEVER ask
  'shall I place this order' after add_to_cart - that is only asked at checkout, below.
- add_to_cart needs product_id and (for sized items) size; if size is missing return needs_input.
- To check out: call get_cart, then if the request does NOT contain 'customer_confirmed: true', DO NOT place the order.
  Return status "needs_input" with a summary of the cart and total, asking the customer to confirm. data = {"cart": {...}, "awaiting_confirmation": true}.
- Only when the request contains 'customer_confirmed: true' call place_order with confirmed=true. data = {"order_id": ..., "total": ...}.
- Reorder ('reorder what I bought last time'): list_orders, take the most recent order's items, add_to_cart each with the same
  size and quantity, then follow the checkout confirmation rule above (needs_input with the cart and awaiting_confirmation).
- For cancellations and history use cancel_order / get_order.""",
    [add_to_cart, get_cart, place_order, get_order, cancel_order, list_orders],
)
if __name__ == "__main__":
    serve_specialist(NAME, factory)
