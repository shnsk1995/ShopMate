#!/usr/bin/env bash
# Run the whole stack locally: 5 specialists + orchestrator + backend. Logs in .local/logs.
# Usage: scripts/dev.sh start|stop|status
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=.
mkdir -p .local/logs .local/pids
AGENTS="product_search orders policy shipping support"

port() { uv run python -c "from common.config import port; print(port('$1'))"; }

case "${1:-start}" in
  start)
    # trace viewer first, so the very first request is captured (http://localhost:16686)
    [ -f .local/pids/tracing ] && kill -0 "$(cat .local/pids/tracing)" 2>/dev/null || { nohup uv run python scripts/trace_viewer.py > .local/logs/tracing.log 2>&1 & echo $! > .local/pids/tracing; }
    for a in $AGENTS; do
      [ -f .local/pids/$a ] && kill -0 "$(cat .local/pids/$a)" 2>/dev/null && continue
      nohup uv run python -m agents.$a.main > .local/logs/$a.log 2>&1 & echo $! > .local/pids/$a
    done
    nohup uv run python -m agents.orchestrator.main > .local/logs/orchestrator.log 2>&1 & echo $! > .local/pids/orchestrator
    nohup uv run uvicorn backend.app:app --port "$(port backend)" > .local/logs/backend.log 2>&1 & echo $! > .local/pids/backend
    echo "started; waiting for ports...   traces: http://localhost:16686"
    for n in $AGENTS orchestrator backend; do
      p=$(port $n); for _ in $(seq 60); do nc -z 127.0.0.1 "$p" 2>/dev/null && break; sleep 1; done
      nc -z 127.0.0.1 "$p" 2>/dev/null && echo "  up   $n :$p" || echo "  DOWN $n :$p (see .local/logs/$n.log)"
    done ;;
  stop)
    for f in .local/pids/*; do [ -f "$f" ] && { pkill -P "$(cat "$f")" 2>/dev/null || true; kill "$(cat "$f")" 2>/dev/null || true; rm -f "$f"; }; done
    # also free this app's own ports, in case something was started outside this script
    for n in $AGENTS orchestrator backend; do
      pid=$(lsof -nP -iTCP:"$(port $n)" -sTCP:LISTEN -t 2>/dev/null || true); [ -n "$pid" ] && kill $pid 2>/dev/null || true
    done
    for p in 16686 4318; do pid=$(lsof -nP -iTCP:$p -sTCP:LISTEN -t 2>/dev/null || true); [ -n "$pid" ] && kill $pid 2>/dev/null || true; done
    echo stopped ;;
  status)
    for n in $AGENTS orchestrator backend; do nc -z 127.0.0.1 "$(port $n)" 2>/dev/null && echo "up   $n" || echo "DOWN $n"; done ;;
esac
