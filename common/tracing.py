"""OpenTelemetry tracing: one trace per chat request, across backend -> orchestrator -> specialists -> tools -> models.

Enable in assistant.config.yaml (`observability.tracing: true`, `otlp_endpoint: http://127.0.0.1:4318`) or with the
standard env var OTEL_EXPORTER_OTLP_ENDPOINT. TRACING=off disables. In AgentCore Runtime the platform sets the
endpoint itself, so the same code needs no changes. Any OTLP viewer works (Jaeger, Langfuse, CloudWatch GenAI).

What links the hops: HTTP clients inject a `traceparent` header and servers extract it, so the orchestrator's
spans and each specialist's spans end up in the same trace. Strands adds spans for every agent run, model call
and tool call; we add business attributes (correlation id, customer, tool path, error code).
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from common.config import cfg

_done = False


def _settings() -> tuple[bool, str | None]:
    o = cfg().get("observability") or {}
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or o.get("otlp_endpoint")
    on = os.environ.get("TRACING") != "off" and (bool(o.get("tracing")) or bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")))
    return on and bool(endpoint), endpoint


def setup_tracing(service: str, app=None) -> bool:
    """Call once at process start. `app` is the FastAPI/Starlette app to instrument (server side). Returns enabled?"""
    global _done
    if os.environ.get("AGENT_OBSERVABILITY_ENABLED") == "true":
        return True  # AgentCore Runtime: the AWS OpenTelemetry distro (opentelemetry-instrument) already configured tracing
    enabled, endpoint = _settings()
    if not enabled:
        return False
    if not _done:
        os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = endpoint
        os.environ.setdefault("OTEL_SERVICE_NAME", f"{cfg()['app_name']}-{service}")
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from strands.telemetry import StrandsTelemetry

        StrandsTelemetry().setup_otlp_exporter()
        HTTPXClientInstrumentor().instrument()
        _done = True
    if app is not None:
        from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

        # server side of the hop: continues the caller's trace. receive/send spans (one per streamed chunk) are noise.
        app.add_middleware(OpenTelemetryMiddleware, exclude_spans=["receive", "send"])
    return True


def current_trace_id() -> str | None:
    try:
        from opentelemetry import trace
    except ImportError:  # e.g. Lambda package without OpenTelemetry
        return None

    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def annotate(**attrs) -> None:
    """Add attributes to the current span (no-op without tracing)."""
    try:
        from opentelemetry import trace
    except ImportError:
        return

    span = trace.get_current_span()
    for k, v in attrs.items():
        if v is not None:
            span.set_attribute(k, v)


@contextmanager
def span(name: str, **attrs) -> Iterator:
    try:
        from opentelemetry import trace
    except ImportError:
        yield None
        return

    with trace.get_tracer("commerce-assistant").start_as_current_span(name) as s:
        for k, v in attrs.items():
            if v is not None:
                s.set_attribute(k, v)
        yield s
