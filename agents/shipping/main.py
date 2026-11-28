from agents.common import (
    build_specialist,
    get_order,
    list_orders,
    quote_shipping,
    serve_specialist,
    track_shipment,
    update_address,
)

NAME = "shipping"
factory = build_specialist(
    NAME,
    "Shipping options, delivery estimates, tracking and delivery address changes.",
    """You handle shipping questions.
- 'When will my order arrive' -> track_shipment (default latest order); data = {"order_id","status","estimated_delivery"}.
- Address change -> update_address needs order_id and the full new address; if the new address is missing return needs_input.
  If the tool returns ALREADY_SHIPPED, return status "error" with that code and explain.
- Shipping options/prices -> quote_shipping.""",
    [quote_shipping, track_shipment, update_address, get_order, list_orders],
)
if __name__ == "__main__":
    serve_specialist(NAME, factory)
