"""Call the MCP tools on AgentCore Gateway (IAM / SigV4). Used instead of local handlers when a Gateway URL is set.

Why the Gateway matters: business rules (AgentCore Policy, Cedar) are enforced HERE, outside the model's control.
A prompt can be argued with; a Gateway policy cannot.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from functools import lru_cache

from common.config import ROOT, cfg

TARGET = "tools"
_POLICY_HINTS = ("policy", "forbid", "not authorized", "unauthorized", "access denied", "denied")


@lru_cache
def gateway_url() -> str | None:
    """env GATEWAY_URL > .local/gateway.json > SSM (when AGENT_DISCOVERY=ssm). None = use local tools."""
    if os.environ.get("USE_GATEWAY") == "off":
        return None
    if os.environ.get("GATEWAY_URL"):
        return os.environ["GATEWAY_URL"]
    f = ROOT / ".local" / "gateway.json"
    if f.exists():
        return json.loads(f.read_text()).get("gateway_url")
    if os.environ.get("AGENT_DISCOVERY") == "ssm":
        import boto3

        try:
            return boto3.client("ssm", region_name=cfg()["region"]).get_parameter(
                Name=f"/{cfg()['app_name']}/{cfg()['owner']}/gateway-url")["Parameter"]["Value"]
        except Exception:
            return None
    return None


def _err(code: str, message: str, retryable: bool = False) -> dict:
    return {"error": {"code": code, "message": message, "retryable": retryable}}


def interpret(result: dict) -> dict:
    """Turn an MCP tool result into the contract shape ({...data} or {"error": {...}})."""
    text = "".join(b.get("text", "") for b in result.get("content", []) if isinstance(b, dict))
    if result.get("status") == "error" or result.get("isError"):
        low = text.lower()
        if any(h in low for h in _POLICY_HINTS):
            return _err("POLICY_DENIED", "This action is not allowed by business policy and needs a human agent.")
        return _err("GATEWAY_ERROR", text[:200] or "tool call failed", True)
    try:
        out = json.loads(text)
        return out if isinstance(out, dict) else {"result": out}
    except json.JSONDecodeError:
        return _err("GATEWAY_ERROR", "unreadable tool response", True)


class GatewayClient:
    """One long-lived MCP session, re-opened if it breaks. Thread-safe (tools run in worker threads)."""

    def __init__(self, url: str, client_factory=None) -> None:
        self.url, self._lock, self._client = url, threading.Lock(), None
        self._factory = client_factory or self._default_factory

    def _default_factory(self):
        from mcp_proxy_for_aws.client import aws_iam_streamablehttp_client
        from strands.tools.mcp import MCPClient

        return MCPClient(lambda: aws_iam_streamablehttp_client(self.url, "bedrock-agentcore", cfg()["region"]))

    def _connect(self):
        c = self._factory()
        c.start()
        return c

    def call(self, tool: str, args: dict) -> dict:
        for attempt in (1, 2):
            try:
                with self._lock:
                    if self._client is None:
                        self._client = self._connect()
                    client = self._client
                return interpret(client.call_tool_sync(str(uuid.uuid4()), f"{TARGET}___{tool}", args))
            except Exception as e:  # dropped session: reconnect once, then report
                with self._lock:
                    self._client = None
                if attempt == 2:
                    return _err("GATEWAY_UNAVAILABLE", f"{type(e).__name__}", True)
        return _err("GATEWAY_UNAVAILABLE", "unreachable", True)


_client: GatewayClient | None = None


def gateway_call(tool: str, args: dict) -> dict | None:
    """Result via the Gateway, or None when no Gateway is configured (caller falls back to local handlers)."""
    global _client
    url = gateway_url()
    if not url:
        return None
    if _client is None or _client.url != url:
        _client = GatewayClient(url)
    return _client.call(tool, args)
