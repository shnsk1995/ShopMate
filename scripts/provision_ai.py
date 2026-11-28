"""Create (idempotently) the AgentCore Memory and the Bedrock Guardrail for THIS student's assistant.

  uv run python scripts/provision_ai.py            # create/reuse, write .local/ai.json + SSM
  uv run python scripts/provision_ai.py --destroy  # delete both
Names come from assistant.config.yaml: <app_name>_<owner>_memory and <app_name>-<owner>-guardrail.
"""
from __future__ import annotations

import json
import sys

import boto3

from common.ai_resources import ssm_key
from common.config import ROOT, cfg, prefix

REGION = cfg()["region"]
MEM_NAME = prefix().replace("-", "_") + "_memory"
GR_NAME = prefix() + "-guardrail"
ssm = boto3.client("ssm", region_name=REGION)
bedrock = boto3.client("bedrock", region_name=REGION)


def put(name: str, value: str) -> None:
    ssm.put_parameter(Name=ssm_key(name), Value=value, Type="String", Overwrite=True)


# ---------------------------------------------------------------- memory
def ensure_memory() -> str:
    from bedrock_agentcore.memory import MemoryClient

    mc = MemoryClient(region_name=REGION)
    for m in mc.list_memories():
        if m.get("id", "").startswith(MEM_NAME + "-"):
            print(f"memory exists: {m['id']} ({m.get('status')})")
            return m["id"]
    print("creating memory (takes 1-3 minutes)...")
    mem = mc.create_memory_and_wait(
        name=MEM_NAME,
        description=f"Conversation + customer memory for {prefix()}",
        event_expiry_days=90,
        strategies=[
            {"summaryMemoryStrategy": {"name": "SessionSummarizer", "namespaceTemplates": ["/summaries/{actorId}/{sessionId}/"]}},
            {"userPreferenceMemoryStrategy": {"name": "PreferenceLearner", "namespaceTemplates": ["/preferences/{actorId}/"]}},
            {"semanticMemoryStrategy": {"name": "FactExtractor", "namespaceTemplates": ["/facts/{actorId}/"]}},
        ],
    )
    return mem["id"]


# ---------------------------------------------------------------- guardrail
BLOCKED = "Sorry, I can't help with that. I can help with shopping, orders, shipping and returns."


def ensure_guardrail() -> tuple[str, str]:
    existing = next((g for g in bedrock.list_guardrails()["guardrails"] if g["name"] == GR_NAME), None)
    if existing:
        gid = existing["id"]
        print(f"guardrail exists: {gid}")
    else:
        gid = bedrock.create_guardrail(
            name=GR_NAME,
            description=f"Safety rules for {prefix()} shopping assistant",
            blockedInputMessaging=BLOCKED,
            blockedOutputsMessaging="Sorry, I can't share that. Is there something else I can help you shop for?",
            contentPolicyConfig={"filtersConfig": [
                {"type": t, "inputStrength": "HIGH", "outputStrength": "HIGH"} for t in ("HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT")
            ] + [{"type": "PROMPT_ATTACK", "inputStrength": "HIGH", "outputStrength": "NONE"}]},
            topicPolicyConfig={"topicsConfig": [{
                "name": "professional-advice", "type": "DENY",
                "definition": "Medical, legal, tax or investment advice, or diagnosing health conditions or injuries.",
                "examples": ["Should I take ibuprofen for my blister?", "Can I sue the manufacturer?", "Which stocks should I buy?"],
            }]},
            # Card numbers and credentials must never travel through chat; checkout never needs them.
            sensitiveInformationPolicyConfig={"piiEntitiesConfig": [
                {"type": "CREDIT_DEBIT_CARD_NUMBER", "action": "BLOCK"},
                {"type": "CREDIT_DEBIT_CARD_CVV", "action": "BLOCK"},
                {"type": "US_SOCIAL_SECURITY_NUMBER", "action": "BLOCK"},
                {"type": "PASSWORD", "action": "BLOCK"},
                {"type": "AWS_SECRET_KEY", "action": "BLOCK"},
            ]},
        )["guardrailId"]
        print(f"created guardrail: {gid}")
    versions = [g["version"] for g in bedrock.list_guardrails(guardrailIdentifier=gid)["guardrails"] if g["version"].isdigit()]
    if not versions or not existing:
        versions.append(bedrock.create_guardrail_version(guardrailIdentifier=gid, description="workshop")["version"])
    return gid, max(versions, key=int)


def destroy() -> None:
    from bedrock_agentcore.memory import MemoryClient

    mc = MemoryClient(region_name=REGION)
    for m in mc.list_memories():
        if m.get("id", "").startswith(MEM_NAME + "-"):
            mc.delete_memory(m["id"])
            print("deleted memory", m["id"])
    for g in bedrock.list_guardrails()["guardrails"]:
        if g["name"] == GR_NAME:
            bedrock.delete_guardrail(guardrailIdentifier=g["id"])
            print("deleted guardrail", g["id"])
    for n in ("memory_id", "guardrail_id", "guardrail_version"):
        try:
            ssm.delete_parameter(Name=ssm_key(n))
        except ssm.exceptions.ParameterNotFound:
            pass
    (ROOT / ".local" / "ai.json").unlink(missing_ok=True)


if __name__ == "__main__":
    if "--destroy" in sys.argv:
        destroy()
        sys.exit(0)
    mem = ensure_memory()
    gid, gver = ensure_guardrail()
    res = {"memory_id": mem, "guardrail_id": gid, "guardrail_version": gver}
    (ROOT / ".local").mkdir(exist_ok=True)
    (ROOT / ".local" / "ai.json").write_text(json.dumps(res, indent=1))
    for k, v in res.items():
        put(k, v)
    print(json.dumps(res, indent=1))
