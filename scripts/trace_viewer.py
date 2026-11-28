"""Zero-install local trace viewer: an OTLP/HTTP receiver (:4318) plus a web page (:16686).

  uv run python scripts/trace_viewer.py      # then open http://localhost:16686 and chat in the app

Shows each chat request as a timeline: backend -> orchestrator -> specialist -> model / tool calls, with durations,
token counts and errors. Traces are kept in memory (last 200); for anything durable use Jaeger/Langfuse/CloudWatch.
"""
from __future__ import annotations

import html
import json
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

MAX_TRACES = 200
TRACES: OrderedDict[str, list[dict]] = OrderedDict()
LOCK = threading.Lock()


def _val(v) -> object:
    k = v.WhichOneof("value")
    return getattr(v, k) if k else ""


def ingest(body: bytes) -> None:
    req = ExportTraceServiceRequest()
    req.ParseFromString(body)
    with LOCK:
        for rs in req.resource_spans:
            res = {a.key: _val(a.value) for a in rs.resource.attributes}
            for ss in rs.scope_spans:
                for s in ss.spans:
                    tid = s.trace_id.hex()
                    TRACES.setdefault(tid, []).append({
                        "id": s.span_id.hex(), "parent": s.parent_span_id.hex() or None, "name": s.name,
                        "service": res.get("service.name", "?"), "start": s.start_time_unix_nano, "end": s.end_time_unix_nano,
                        "error": s.status.code == 2, "attrs": {a.key: _val(a.value) for a in s.attributes}})
                    TRACES.move_to_end(tid)
        while len(TRACES) > MAX_TRACES:
            TRACES.popitem(last=False)


CSS = ("body{font:14px -apple-system,Segoe UI,sans-serif;margin:24px;color:#0f172a}a{color:#2563eb;text-decoration:none}"
       "table{border-collapse:collapse;width:100%}td,th{padding:6px 10px;border-bottom:1px solid #e2e8f0;text-align:left}"
       ".row{display:flex;align-items:center;border-bottom:1px solid #f1f5f9;padding:3px 0}.nm{width:46%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}"
       ".bar{position:relative;flex:1;height:14px;background:#f1f5f9;border-radius:3px}.fill{position:absolute;height:14px;background:#6366f1;border-radius:3px;min-width:2px}"
       ".err .fill{background:#dc2626}.svc{color:#64748b;font-size:12px}.d{width:80px;text-align:right;color:#475569}.meta{color:#64748b;font-size:12px}")
SHOW = ("correlation_id", "enduser.id", "tool.name", "tool.error_code", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
        "gen_ai.request.model", "http.status_code")


def page(title: str, body: str) -> bytes:
    return f"<!doctype html><meta charset=utf-8><title>{title}</title><style>{CSS}</style>{body}".encode()


def index() -> bytes:
    rows = []
    with LOCK:
        items = list(TRACES.items())[::-1]
    for tid, spans in items:
        root = min(spans, key=lambda s: s["start"])
        dur = (max(s["end"] for s in spans) - root["start"]) / 1e6
        corr = next((s["attrs"].get("correlation_id") for s in spans if s["attrs"].get("correlation_id")), "")
        err = "⚠" if any(s["error"] for s in spans) else ""
        svcs = ", ".join(sorted({s["service"] for s in spans}))
        rows.append(f"<tr><td><a href='/trace/{tid}'>{tid[:12]}</a></td><td>{html.escape(root['name'])}</td><td>{dur:,.0f} ms</td>"
                    f"<td>{len(spans)}</td><td>{html.escape(svcs)}</td><td class=meta>{html.escape(str(corr))[:36]}</td><td>{err}</td></tr>")
    table = "<table><tr><th>trace</th><th>root</th><th>duration</th><th>spans</th><th>services</th><th>correlation id</th><th></th></tr>" + "".join(rows) + "</table>"
    return page("Traces", f"<h2>Traces <span class=meta>({len(items)}) — refresh to update</span></h2>{table if rows else '<p>No traces yet. Send a chat message.</p>'}")


def trace_page(tid: str) -> bytes:
    with LOCK:
        spans = list(TRACES.get(tid, []))
    if not spans:
        return page("Not found", "<p>Unknown trace. <a href='/'>Back</a></p>")
    t0, t1 = min(s["start"] for s in spans), max(s["end"] for s in spans)
    total = max(t1 - t0, 1)
    kids: dict[str | None, list[dict]] = {}
    ids = {s["id"] for s in spans}
    for s in sorted(spans, key=lambda s: s["start"]):
        kids.setdefault(s["parent"] if s["parent"] in ids else None, []).append(s)
    out: list[str] = []

    def walk(parent, depth):
        for s in kids.get(parent, []):
            left, width = (s["start"] - t0) / total * 100, (s["end"] - s["start"]) / total * 100
            meta = " · ".join(f"{k.split('.')[-1]}={s['attrs'][k]}" for k in SHOW if k in s["attrs"])
            out.append(f"<div class='row {'err' if s['error'] else ''}' title='{html.escape(json.dumps(s['attrs'], default=str)[:1500])}'>"
                       f"<div class=nm style='padding-left:{depth * 18}px'>{html.escape(s['name'])} <span class=svc>{html.escape(s['service'])}</span>"
                       f"<div class=meta style='padding-left:0'>{html.escape(meta)}</div></div>"
                       f"<div class=bar><div class=fill style='left:{left:.2f}%;width:{width:.2f}%'></div></div>"
                       f"<div class=d>{(s['end'] - s['start']) / 1e6:,.0f} ms</div></div>")
            walk(s["id"], depth + 1)

    walk(None, 0)
    return page(f"Trace {tid[:8]}", f"<p><a href='/'>← all traces</a></p><h2>Trace {tid} <span class=meta>{total / 1e6:,.0f} ms, {len(spans)} spans</span></h2>"
                + "".join(out))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): ...

    def _send(self, body: bytes, code=200, ctype="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.rstrip("/") == "/v1/traces":
            try:
                ingest(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                self._send(b"", 200, "application/x-protobuf")
            except Exception as e:  # a bad payload must never kill the viewer
                self._send(str(e).encode(), 400, "text/plain")
        else:
            self._send(b"", 404)

    def do_GET(self):
        path = urlparse(self.path).path
        self._send(index() if path == "/" else trace_page(path.split("/")[-1]) if path.startswith("/trace/") else b"not found",
                   200 if path == "/" or path.startswith("/trace/") else 404)


def main() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 16686), H)
    rcv = ThreadingHTTPServer(("127.0.0.1", 4318), H)
    threading.Thread(target=rcv.serve_forever, daemon=True).start()
    print("trace viewer: http://localhost:16686   (OTLP/HTTP receiver on :4318)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
