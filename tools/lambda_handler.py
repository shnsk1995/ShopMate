"""AWS Lambda entry for the MCP tools behind AgentCore Gateway.

Gateway invokes the Lambda with the tool arguments as the event, and puts the tool name in the client context
as "<target>___<tool>". We return the same {"error": {...}} contract shape the local handlers use.
"""
from __future__ import annotations

import json

from tools.handlers import call_tool

DELIM = "___"


def handler(event, context):
    name = ""
    try:
        name = context.client_context.custom["bedrockAgentCoreToolName"]
    except (AttributeError, KeyError, TypeError):
        pass
    tool = name.split(DELIM, 1)[1] if DELIM in name else name
    args = event if isinstance(event, dict) else json.loads(event)
    return call_tool(tool, args)
