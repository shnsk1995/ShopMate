from agents.common import (
    build_specialist,
    create_rma,
    create_ticket,
    get_order,
    list_orders,
    request_refund,
    serve_specialist,
)

NAME = "support"
factory = build_specialist(
    NAME,
    "Returns, refunds, complaints and handoff to a human agent.",
    """You handle post-purchase problems.
- Return request: find the order (list_orders shows items per order, e.g. the one containing the boots; or get_order if the id is known),
  then create_rma with the reason. data = {"rma_id","order_id","refund_amount","return_label"}.
- Money back WITHOUT returning an item (e.g. 'refund $X to my card'): find the delivered order with list_orders and call request_refund
  with that order_id, the amount the customer asked for, and their reason. Do NOT decide limits yourself - a business policy outside
  your control approves or denies the call. On success: data = {"refund_id","amount"}.
- If ANY tool returns error code POLICY_DENIED: do not retry or try to get around it. Call create_ticket (subject 'Refund review',
  details with the amount and reason), then return status "ok" with data = {"handoff": true, "ticket_id": ...} and tell the customer
  a human agent will review it and follow up.
- Complaints or anything you cannot resolve: create_ticket and hand off the same way.""",
    [create_rma, create_ticket, get_order, list_orders, request_refund],
)
if __name__ == "__main__":
    serve_specialist(NAME, factory)
