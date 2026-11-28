"""Every tool and agent must match contracts/. CI fails the PR on drift."""
import inspect
import json

import pytest
from pydantic import ValidationError

from common.config import ROOT
from contracts.models import Context, Envelope, Response
from tools.handlers import TOOLS

SCHEMAS = json.loads((ROOT / "contracts" / "tools.json").read_text())


def test_every_contract_tool_is_implemented_and_vice_versa():
    assert set(SCHEMAS) == set(TOOLS)


@pytest.mark.parametrize("name", sorted(SCHEMAS))
def test_tool_inputs_match_schema(name):
    declared = set(SCHEMAS[name]["input"])
    required = {k for k, v in SCHEMAS[name]["input"].items() if not v.endswith("?")}
    params = {k for k, p in inspect.signature(TOOLS[name]).parameters.items() if p.kind != p.VAR_KEYWORD}
    assert declared == params, f"{name}: schema {declared} vs handler {params}"
    for k in required:
        assert inspect.signature(TOOLS[name]).parameters[k].default is inspect.Parameter.empty or k in ("confirmed", "query")


def test_model_visible_tool_wrappers_do_not_expose_customer_id():
    from strands.tools.decorator import DecoratedFunctionTool

    from agents import common
    wrappers = [v for v in vars(common).values() if isinstance(v, DecoratedFunctionTool)]
    assert wrappers
    for w in wrappers:
        assert "customer_id" not in w.tool_spec["inputSchema"]["json"]["properties"], w.tool_name


def test_every_wrapper_maps_to_a_contract_tool():
    from strands.tools.decorator import DecoratedFunctionTool

    from agents import common
    names = {v.tool_name for v in vars(common).values() if isinstance(v, DecoratedFunctionTool)}
    assert names == set(SCHEMAS)


def test_response_shape():
    Response.model_validate({"status": "ok", "message": "m", "data": {"order_id": "O-1"}})
    Response.model_validate({"status": "error", "message": "m", "error": {"code": "OUT_OF_STOCK", "retryable": False}})
    with pytest.raises(ValidationError):
        Response.model_validate({"status": "maybe", "message": "m"})


def test_envelope_roundtrip():
    e = Envelope(request="r", context=Context(customer_id="C-1", session_id="s", correlation_id="c"))
    assert Envelope.model_validate_json(e.model_dump_json()).context.customer_id == "C-1"
