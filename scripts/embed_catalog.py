"""Embed every product that has no vector yet (Bedrock Titan v2, ~$0.006 for 2,000 products).

  PYTHONPATH=. uv run python scripts/embed_catalog.py [--all]      # --all re-embeds everything
"""
from __future__ import annotations

import sys

from common.db import db
from common.embed_job import embed_missing


def main() -> int:
    ok, n = embed_missing(db(), everything="--all" in sys.argv)
    print(f"done: {ok}/{n} embedded")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
