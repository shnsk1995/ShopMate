"""Text -> 1024-dim vector with Bedrock Titan Text Embeddings v2 (cosine-normalised).

Used to embed the catalogue (scripts/embed_catalog.py) and every semantic search query. Returns None on any
failure so search can fall back to keyword matching instead of failing the customer's request."""
from __future__ import annotations

import functools
import json
import os

import boto3
from botocore.config import Config

from common.config import cfg
from common.log import log

DIMENSIONS = 1024


@functools.lru_cache(maxsize=1)
def _client():
    return boto3.client("bedrock-runtime", region_name=cfg()["region"],
                        config=Config(read_timeout=15, connect_timeout=3, retries={"max_attempts": 6, "mode": "adaptive"}))


def enabled() -> bool:
    return os.environ.get("SEMANTIC_SEARCH", "on") != "off"


def embed(text: str) -> list[float] | None:
    text = " ".join((text or "").split())[:8000]
    if not text or not enabled():
        return None
    try:
        r = _client().invoke_model(modelId=cfg()["models"]["embedding"],
                                   body=json.dumps({"inputText": text, "dimensions": DIMENSIONS, "normalize": True}))
        return json.loads(r["body"].read())["embedding"]
    except Exception as e:  # noqa: BLE001 - search must degrade, not fail
        log("embed_failed", None, error=type(e).__name__)
        return None


@functools.lru_cache(maxsize=512)
def embed_query(text: str) -> tuple[float, ...] | None:
    v = embed(text)
    return tuple(v) if v else None


def vector_literal(v) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def product_text(p: dict) -> str:
    """What gets embedded: the words a shopper might use."""
    return ". ".join(x for x in (p["name"], p.get("brand"), p["category"].replace("-", " "), p.get("color"), p.get("description")) if x)
