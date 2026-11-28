"""Business rules, defined once in contracts/policies.json.

Two enforcers read the same file:
  * AgentCore Policy (Cedar) at the Gateway - the real control in AWS. `cedar_forbid()` generates its statement.
  * `evaluate()` - an emulator so a laptop without a Gateway behaves identically.
"""
from __future__ import annotations

import json
from pathlib import Path

RULES: dict = json.loads((Path(__file__).parent / "policies.json").read_text())


def denied(tool: str, args: dict) -> bool:
    """True if a rule forbids this tool call."""
    rule = RULES.get(tool)
    if not rule:
        return False
    cond = rule["forbid_when"]
    try:
        return float(args.get(cond["field"])) > float(cond["greater_than"])
    except (TypeError, ValueError):
        return False  # malformed input is the tool's validation problem, not a policy decision


def _field_type(tool: str, field: str) -> str:
    spec = json.loads((Path(__file__).parent / "tools.json").read_text())
    return spec[tool]["input"][field].rstrip("?")


def cedar_forbid(tool: str, gateway_arn: str, target: str = "tools") -> str:
    """The Cedar `forbid` statement for one rule. Everything else is allowed by a separate permit policy.

    The Gateway generates its Cedar schema from the tool's input schema: JSON `number` becomes Cedar `decimal`, which has
    no `>` operator (only .greaterThan()), while `integer` becomes `Long`. Using the wrong form fails validation."""
    c = RULES[tool]["forbid_when"]
    attr, limit = f"context.input.{c['field']}", float(c["greater_than"])
    if _field_type(tool, c["field"]) == "integer":
        cond = f"{attr} > {int(limit)}"
    else:
        cond = f'{attr}.greaterThan(decimal("{limit:.2f}"))'
    return (f'forbid(principal is AgentCore::IamEntity, action == AgentCore::Action::"{target}___{tool}", resource == AgentCore::Gateway::"{gateway_arn}") '
            f"when {{ {cond} }};")
