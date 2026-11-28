"""One JSON line per event, always carrying correlation_id. Never pass addresses, tokens or card data."""
from __future__ import annotations

import json
import sys
import time


def log(event: str, correlation_id: str | None = None, **fields) -> None:
    from common.tracing import current_trace_id  # lazy: logging must work even if tracing is off

    print(json.dumps({"ts": round(time.time(), 3), "event": event, "correlation_id": correlation_id,
                      "trace_id": current_trace_id(), **fields}, default=str),
          file=sys.stderr, flush=True)
