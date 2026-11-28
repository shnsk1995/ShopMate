"""Container entrypoint: start the agent named in the AGENT env var (orchestrator, product_search, orders, ...)."""
from __future__ import annotations

import os
import runpy
import sys

AGENTS = {"orchestrator", "product_search", "orders", "policy", "shipping", "support"}

if __name__ == "__main__":
    name = os.environ.get("AGENT", "")
    if name not in AGENTS:
        sys.exit(f"AGENT must be one of {sorted(AGENTS)}, got {name!r}")
    runpy.run_module(f"agents.{name}.main", run_name="__main__")
