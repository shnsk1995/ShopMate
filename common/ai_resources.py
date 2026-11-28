"""Where the Memory + Guardrail ids come from: env vars > .local/ai.json (local) > SSM (AWS)."""
from __future__ import annotations

import json
import os
from functools import lru_cache

from common.config import ROOT, cfg


def ssm_key(name: str) -> str:
    return f"/{cfg()['app_name']}/{cfg()['owner']}/ai/{name}"


def ai_resources() -> dict:
    """{memory_id, guardrail_id, guardrail_version, knowledge_base_id}; any may be missing (the feature is then off).
    AI_RESOURCES=off disables both (unit tests, or running without Memory/Guardrails)."""
    return {} if os.environ.get("AI_RESOURCES") == "off" else _load()


@lru_cache
def _load() -> dict:
    out = {k: os.environ.get(k.upper()) for k in ("memory_id", "guardrail_id", "guardrail_version", "knowledge_base_id")}
    f = ROOT / ".local" / "ai.json"
    if f.exists():
        out = {k: out[k] or json.loads(f.read_text()).get(k) for k in out}
    if os.environ.get("AGENT_DISCOVERY") == "ssm" and not all(out.values()):
        import boto3

        ssm = boto3.client("ssm", region_name=cfg()["region"])
        for k in out:
            if not out[k]:
                try:
                    out[k] = ssm.get_parameter(Name=ssm_key(k))["Parameter"]["Value"]
                except ssm.exceptions.ParameterNotFound:
                    pass
    return out
