import json
import os

import boto3
from strands import tool

from agents.common import build_specialist, serve_specialist
from common.ai_resources import ai_resources
from common.config import cfg, theme_dir

NAME = "policy"


@tool
def retrieve_policy(query: str) -> str:
    """Search store policy documents (returns, warranty, shipping, privacy). Returns relevant passages."""
    kb = os.environ.get("KNOWLEDGE_BASE_ID") or ai_resources().get("knowledge_base_id")
    if kb:  # AWS: Bedrock Knowledge Base on S3 Vectors
        r = boto3.client("bedrock-agent-runtime", region_name=cfg()["region"]).retrieve(
            knowledgeBaseId=kb, retrievalQuery={"text": query[:1000]},
            retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 4}})
        return json.dumps([x["content"]["text"] for x in r["retrievalResults"]])
    words = {w for w in query.lower().split() if len(w) > 3}  # local fallback: keyword overlap
    scored = []
    for f in (theme_dir() / "policies").glob("*.md"):
        text = f.read_text()
        scored.append((sum(w in text.lower() for w in words), f.stem, text))
    scored.sort(reverse=True)
    return json.dumps([{"doc": n, "text": t} for s, n, t in scored[:2]])


factory = build_specialist(
    NAME,
    "Answers return, warranty, shipping and privacy policy questions from the policy documents.",
    """Answer ONLY from retrieve_policy results; cite the policy name. If the policies do not cover it, say so (status ok, say you don't know).
data = {"policy": "<document name>"}. Keep answers under 100 words.""",
    [retrieve_policy],
)
if __name__ == "__main__":
    serve_specialist(NAME, factory)
