"""Integration contracts. Provided; contracts may only GROW (new optional fields)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Context(BaseModel):
    customer_id: str
    session_id: str
    correlation_id: str
    cart_id: str | None = None
    order_id: str | None = None
    locale: str = "en-US"
    email: str | None = None  # verified by the login system; only the orchestrator ever sees it


class Envelope(BaseModel):
    """Orchestrator -> specialist. Specialists never see the conversation."""
    request: str
    context: Context


class ErrorInfo(BaseModel):
    code: str
    retryable: bool = False


class Response(BaseModel):
    """Every specialist reply."""
    status: Literal["ok", "needs_input", "error"]
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    error: ErrorInfo | None = None
