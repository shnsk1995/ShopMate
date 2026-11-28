import json

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.starlette import StarletteInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from common import tracing


def test_disabled_tracing_is_a_noop(monkeypatch):
    monkeypatch.setenv("TRACING", "off")
    assert tracing.setup_tracing("x") is False
    tracing.annotate(foo="bar")  # must not raise
    with tracing.span("s", a=1):
        assert tracing.current_trace_id() is None


def test_trace_context_crosses_an_http_hop():
    """backend -> specialist is plain HTTP: the client must inject traceparent and the server must continue the trace."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    server = FastAPI()
    seen = {}

    @server.get("/work")
    def work():
        seen["trace"] = tracing.current_trace_id()
        return {"ok": True}

    # use a private provider so the test never touches the process-global one
    StarletteInstrumentor.instrument_app(server, tracer_provider=provider)
    HTTPXClientInstrumentor().instrument(tracer_provider=provider)
    try:
        tracer = provider.get_tracer("t")
        with tracer.start_as_current_span("frontdoor") as root:
            from opentelemetry.propagate import inject

            headers: dict = {}
            inject(headers)  # what the instrumented httpx client does on every outgoing call
            from starlette.testclient import TestClient

            with TestClient(server) as c:
                assert c.get("/work", headers=headers).status_code == 200
            expected = format(root.get_span_context().trace_id, "032x")
    finally:
        HTTPXClientInstrumentor().uninstrument()
    server_spans = [s for s in exporter.get_finished_spans() if s.name != "frontdoor"]
    assert server_spans and {format(s.context.trace_id, "032x") for s in server_spans} == {expected}
    assert "traceparent" in headers


def test_log_line_includes_trace_id_inside_a_span(capsys):
    provider = TracerProvider()
    from common.log import log

    with provider.get_tracer("t").start_as_current_span("x"), trace.use_span(trace.get_current_span()):
        log("evt", "corr-1")
    line = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert line["correlation_id"] == "corr-1" and len(line["trace_id"]) == 32
