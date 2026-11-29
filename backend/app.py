"""Backend-for-frontend: verifies login, owns sessions, streams the orchestrator's reply (SSE).

Run locally:  uvicorn backend.app:app --port 8010
In AWS:       Lambda + Lambda Web Adapter, Function URL with RESPONSE_STREAM.
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Iterator
from functools import lru_cache

import httpx
import jwt
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from common.config import cfg, port
from common.identity import clean_email
from common.log import log
from common.tracing import annotate, current_trace_id, setup_tracing

app = FastAPI(title="commerce-assistant-bff")
setup_tracing("backend", app)
app.add_middleware(CORSMiddleware, allow_origins=[o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5180").split(",") if o],
                   allow_methods=["*"], allow_headers=["*"])

USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "")
CLIENT_ID = os.environ.get("COGNITO_CLIENT_ID", "")
AUTH_ON = bool(USER_POOL_ID)


@lru_cache
def _jwks() -> jwt.PyJWKClient:
    region = cfg()["region"]
    return jwt.PyJWKClient(f"https://cognito-idp.{region}.amazonaws.com/{USER_POOL_ID}/.well-known/jwks.json")


def identity(authorization: str | None = Header(default=None), x_dev_customer: str | None = Header(default=None)) -> tuple[str, str | None]:
    """(customer id, email) of the caller. Auth on: from the verified Cognito token (`sub`, `email`). Auth off (local dev): X-Dev-Customer or C-demo."""
    if not AUTH_ON:
        if os.environ.get("ENVIRONMENT") == "prod":  # fail closed: never serve production without login
            raise HTTPException(503, "Authentication is not configured")
        cid = x_dev_customer or "C-demo"
        if not re.match(r"^C-[A-Za-z0-9-]{1,40}$", cid):
            raise HTTPException(400, "Invalid dev customer id")
        return cid, None
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing bearer token")
    token = authorization.split(" ", 1)[1]
    try:
        key = _jwks().get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], options={"verify_aud": False},
                            issuer=f"https://cognito-idp.{cfg()['region']}.amazonaws.com/{USER_POOL_ID}")
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"Invalid token: {e}") from e
    if claims.get("token_use") == "access" and claims.get("client_id") != CLIENT_ID:
        raise HTTPException(401, "Wrong client")
    if claims.get("token_use") == "id" and claims.get("aud") != CLIENT_ID:
        raise HTTPException(401, "Wrong audience")
    return "C-" + claims["sub"][:8], clean_email(claims.get("email"))


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def public_config():
    c = cfg()
    return {"display_name": c["display_name"], "tagline": c["tagline"], "greeting": c["greeting"],
            "auth": {"enabled": AUTH_ON, "user_pool_id": USER_POOL_ID, "client_id": CLIENT_ID, "region": c["region"]}}


KEEPALIVE_SECONDS = float(os.environ.get("SSE_KEEPALIVE_SECONDS", 10))
_DONE = object()
MAX_MESSAGE = 2000
_SESSION_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
RATE_LIMIT = int(os.environ.get("RATE_LIMIT_PER_MIN", 30))
_hits: dict[str, deque] = defaultdict(deque)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE)
    session_id: str | None = None

    @field_validator("message")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("message must not be blank")
        return v

    @field_validator("session_id")
    @classmethod
    def _sid(cls, v: str | None) -> str | None:
        if v is not None and not _SESSION_RE.match(v):
            raise ValueError("invalid session_id")
        return v


def rate_limit(customer_id: str) -> None:
    """Sliding window per customer. In-memory = per Lambda instance; put AWS WAF in front for a hard limit."""
    now, q = time.time(), _hits[customer_id]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(429, "Too many messages - slow down a little.", headers={"Retry-After": str(int(60 - (now - q[0])) + 1)})
    q.append(now)
    if len(_hits) > 10_000:  # bound memory
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
            del _hits[k]


@app.exception_handler(Exception)
async def _unhandled(request, exc):
    log("unhandled", None, path=request.url.path, error=type(exc).__name__)
    return JSONResponse({"detail": "Internal error"}, status_code=500)


def _invoke_orchestrator(payload: dict, session_id: str) -> Iterator[str]:
    """Yield raw SSE `data:` JSON lines from the orchestrator."""
    arn = os.environ.get("ORCHESTRATOR_ARN")
    if not arn:  # local
        url = os.environ.get("ORCHESTRATOR_URL", f"http://127.0.0.1:{port('orchestrator')}/invocations")
        with httpx.stream("POST", url, json=payload, timeout=httpx.Timeout(float(os.environ.get('ORCHESTRATOR_READ_TIMEOUT', 130)), connect=5)) as r:
            for line in r.iter_lines():
                if line.startswith("data: "):
                    yield line[6:]
        return
    import boto3

    client = boto3.client("bedrock-agentcore", region_name=cfg()["region"])
    sid = session_id if len(session_id) >= 33 else (session_id + "-" * 33)[:33]  # runtime sessionId min length 33
    resp = client.invoke_agent_runtime(agentRuntimeArn=arn, runtimeSessionId=sid, payload=json.dumps(payload).encode(),
                                       contentType="application/json", accept="text/event-stream")
    for line in resp["response"].iter_lines():
        line = line.decode() if isinstance(line, bytes) else line
        if line.startswith("data: "):
            yield line[6:]


@app.post("/api/chat")
def chat(body: ChatIn, who: tuple[str, str | None] = Depends(identity)):
    customer_id, email = who
    rate_limit(customer_id)
    session_id = body.session_id or str(uuid.uuid4())
    corr = str(uuid.uuid4())
    payload = {"prompt": body.message, "context": {"customer_id": customer_id, "session_id": f"{customer_id}:{session_id}", "correlation_id": corr,
                                                    **({"email": email} if email else {})}}
    annotate(correlation_id=corr, **{"enduser.id": customer_id, "session.id": session_id})
    log("chat", corr, customer=customer_id, chars=len(body.message))

    def err(code: str, msg: str) -> str:
        return "data: " + json.dumps({"type": "result", "status": "error", "message": msg, "data": {}, "error": {"code": code, "retryable": True}, "correlation_id": corr}) + "\n\n"

    def stream():
        yield f"data: {json.dumps({'type': 'session', 'session_id': session_id, 'correlation_id': corr})}\n\n"
        got_result = False
        # The orchestrator is read in a thread so we can send an SSE comment while it is quiet: proxies (CloudFront allows at most
        # 60 s of silence from an origin) would otherwise cut the stream during a slow specialist call.
        q: queue.Queue = queue.Queue()

        def pump():
            try:
                for raw in _invoke_orchestrator(payload, f"{customer_id}-{session_id}"):
                    q.put(raw)
            except Exception as e:  # noqa: BLE001
                q.put(e)
            finally:
                q.put(_DONE)

        threading.Thread(target=pump, daemon=True).start()
        while True:
            try:
                item = q.get(timeout=KEEPALIVE_SECONDS)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if item is _DONE:
                break
            if isinstance(item, Exception):
                log("orchestrator_unavailable", corr, error=type(item).__name__, detail=str(item)[:200])
                yield err("ORCHESTRATOR_UNAVAILABLE", "Sorry, the assistant is unavailable right now. Please try again.")
                return
            if '"type": "result"' in item or '"type":"result"' in item:
                got_result = True
            yield f"data: {item}\n\n"
        if not got_result:  # stream ended without a final result (crash, cut connection)
            log("stream_incomplete", corr)
            yield err("STREAM_INCOMPLETE", "The reply was interrupted. Please try again.")

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Correlation-Id": corr, "X-Trace-Id": current_trace_id() or ""})
