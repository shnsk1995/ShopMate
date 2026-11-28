import json

import pytest

from agents import gateway as gw
from agents.common import _customer, _run
from contracts import policy
from tools.handlers import call_tool as c


def demo_order(cid: str, n: int) -> str:
    from tools.handlers import _tag

    return f"O-400{n}-{_tag(cid)}"


# ---------------- the rule itself ----------------
@pytest.mark.parametrize("amount,expected", [(500, True), (200.01, True), ("250", True), (200, False), (50, False), (None, False), ("abc", False)])
def test_refund_limit(amount, expected):
    assert policy.denied("request_refund", {"amount": amount}) is expected


def test_only_listed_tools_are_restricted():
    assert not policy.denied("create_rma", {"amount": 10_000}) and not policy.denied("get_cart", {})


def test_cedar_statement_is_generated_from_the_same_rule():
    arn = "arn:aws:bedrock-agentcore:us-east-2:111122223333:gateway/gw-1"
    cedar = policy.cedar_forbid("request_refund", arn)
    limit = policy.RULES["request_refund"]["forbid_when"]["greater_than"]
    assert cedar.startswith("forbid(")
    assert '"tools___request_refund"' in cedar and arn in cedar
    assert f'context.input.amount.greaterThan(decimal("{limit:.2f}"))' in cedar  # `amount` is a JSON number -> Cedar decimal


# ---------------- local emulation in the tool path ----------------
def test_local_path_denies_large_refunds_before_the_tool_runs(monkeypatch):
    monkeypatch.setenv("USE_GATEWAY", "off")
    gw.gateway_url.cache_clear()
    _customer.set("C-pol1")
    out = json.loads(_run("request_refund", order_id=demo_order("C-pol1", 1), amount=500, reason="x"))
    assert out["error"]["code"] == "POLICY_DENIED"
    assert c("list_orders", {"customer_id": "C-pol1"})  # tool itself was never called, nothing refunded
    ok = json.loads(_run("request_refund", order_id=demo_order("C-pol1", 1), amount=50, reason="damaged"))
    assert ok["refund"]["status"] == "approved"


def test_tool_itself_does_not_enforce_the_limit():
    """The limit belongs to Policy. The tool only enforces what is physically valid (<= order total)."""
    r = c("request_refund", {"customer_id": "C-pol2", "order_id": demo_order("C-pol2", 1), "amount": 89.99, "reason": "x"})
    assert "refund" in r
    assert c("request_refund", {"customer_id": "C-pol2", "order_id": demo_order("C-pol2", 1), "amount": 5, "reason": "x"})["error"]["code"] == "INVALID_INPUT"  # exceeds total


def test_refund_validation():
    cid = "C-pol3"
    assert c("request_refund", {"customer_id": cid, "order_id": demo_order("C-pol3", 2), "amount": 10, "reason": "x"})["error"]["code"] == "NOT_RETURNABLE"
    for bad in (0, -5, "abc"):
        assert c("request_refund", {"customer_id": cid, "order_id": demo_order("C-pol3", 1), "amount": bad, "reason": "x"})["error"]["code"] == "INVALID_INPUT"
    assert c("request_refund", {"customer_id": "C-other", "order_id": demo_order("C-pol3", 1), "amount": 10, "reason": "x"})["error"]["code"] == "NOT_FOUND"


# ---------------- Gateway client ----------------
class FakeMCP:
    def __init__(self, result=None, fail_times=0):
        self.result, self.fail, self.calls, self.started = result, fail_times, [], 0

    def start(self):
        self.started += 1

    def call_tool_sync(self, tool_use_id, name, arguments):
        self.calls.append((name, arguments))
        if self.fail:
            self.fail -= 1
            raise ConnectionError("boom")
        return self.result


def text(obj, **kw):
    return {"status": "success", "content": [{"text": json.dumps(obj)}], **kw}


def test_gateway_success_prefixes_tool_name_and_parses_json():
    f = FakeMCP(text({"cart": {"items": []}}))
    out = gw.GatewayClient("https://gw", lambda: f).call("get_cart", {"customer_id": "C-1"})
    assert out == {"cart": {"items": []}} and f.calls == [("tools___get_cart", {"customer_id": "C-1"})]


@pytest.mark.parametrize("msg", ["Tool call not allowed due to policy enforcement", "AccessDenied: forbidden by policy", "Not authorized"])
def test_gateway_policy_denial_becomes_policy_denied(msg):
    f = FakeMCP({"status": "error", "content": [{"text": msg}]})
    assert gw.GatewayClient("https://gw", lambda: f).call("request_refund", {})["error"]["code"] == "POLICY_DENIED"


def test_gateway_other_errors_are_retryable_not_policy():
    f = FakeMCP({"status": "error", "content": [{"text": "lambda timed out"}]})
    err = gw.GatewayClient("https://gw", lambda: f).call("get_cart", {})["error"]
    assert err["code"] == "GATEWAY_ERROR" and err["retryable"]


def test_gateway_reconnects_once_then_reports_unavailable():
    made = []

    def factory():
        made.append(FakeMCP(text({"ok": 1}), fail_times=1 if not made else 0))
        return made[-1]

    assert gw.GatewayClient("https://gw", factory).call("get_cart", {}) == {"ok": 1} and len(made) == 2  # 1st session broke, 2nd worked
    dead = gw.GatewayClient("https://gw", lambda: FakeMCP(fail_times=99))
    assert dead.call("get_cart", {})["error"]["code"] == "GATEWAY_UNAVAILABLE"


def test_unreadable_gateway_response_is_an_error_not_a_crash():
    f = FakeMCP({"status": "success", "content": [{"text": "<html>"}]})
    assert gw.GatewayClient("https://gw", lambda: f).call("get_cart", {})["error"]["code"] == "GATEWAY_ERROR"


def test_no_gateway_configured_means_local_tools(monkeypatch):
    monkeypatch.setenv("USE_GATEWAY", "off")
    gw.gateway_url.cache_clear()
    assert gw.gateway_call("get_cart", {"customer_id": "C-1"}) is None
