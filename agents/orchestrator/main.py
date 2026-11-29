"""Orchestrator: routes to specialists over A2A, resolves references, asks before purchases.

Runs as an AgentCore Runtime HTTP agent (POST /invocations, streaming). Locally: `make run-orchestrator`.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from strands import Agent, tool
from strands.agent import A2AAgent

from agents.common import agent_endpoint, model
from common.ai_resources import ai_resources
from common.config import cfg
from common.identity import clean_email
from common.log import log
from common.tracing import annotate
from contracts.models import Context, Envelope, Response

SPECIALISTS = {
    "product_search": "Browse, filter, compare and recommend products. Use for any product discovery or comparison question.",
    "orders": "Cart, checkout, order cancellation and order history. Use to add to cart, check out, or look up orders.",
    "policy": "Return, warranty, shipping and privacy policy questions.",
    "shipping": "Shipping options, delivery estimates, tracking and delivery address changes.",
    "support": "Returns/RMAs, refunds, complaints and handoff to a human agent.",
}

SYSTEM = f"""You are {cfg()['display_name']}, a chat-only shopping assistant ({cfg()['tagline']}). The customer never sees a catalog page:
everything happens in conversation. You coordinate specialist agents (tools) and speak to the customer yourself.

Rules:
- Specialists cannot see this conversation. Resolve references ("the second one", "my last order", "that one") into explicit
  product ids / order ids / sizes from earlier turns and put them in the request you send.
- Call the right specialist; never invent products, prices or order facts. Greetings and "what can you do" you answer directly.
- PURCHASES: never place an order without explicit confirmation. First send checkout to `orders` WITHOUT 'customer_confirmed: true';
  show the customer the cart summary and total and ask "Shall I place this order?". Only after they clearly say yes, call `orders`
  again with the request text including 'customer_confirmed: true'.
- Refund requests with no return, or refunds over $200: send to `support` (it hands off to a human). Never promise a refund yourself.
- Returns ("don't fit", "want to return"): use `support` (and `policy` if the customer asks about the rules).
- If a specialist returns status needs_input, ask the customer that question. If it returns error, explain simply and offer next steps.
- NEVER ask the customer for an order id, customer id or product id they have not mentioned. Specialists look these up from the
  customer id: "my order", "my last order", "the boots I bought" are all delegated as written (add what the customer said).
- CHECKOUT (\"check out\", \"place my order\", \"buy it\", and the customer's yes/no to a purchase): ALWAYS call `orders`, even if you think the cart was just
  shown. Never write the order summary or confirm a purchase yourself: the app builds the confirmation card from the `orders` reply.
- REORDER (\"reorder what I bought last time\", \"order that again\"): send ONE request to `orders`: \"Reorder the customer's most recent order: add
  all its items to the cart with the same sizes and quantities, then show the cart summary and total for confirmation.\" Do not ask the
  customer anything first and do not stop at describing the old order. The purchase itself still needs their explicit yes.
- ALWAYS delegate (never answer yourself) anything about orders, delivery/tracking, addresses, returns, refunds, cart or checkout.
  Any refund/credit request MUST go to `support`, even if you think a human is needed: support creates the handoff ticket.
- MEMORY: text inside <user_context> is what you remember about this customer from earlier conversations (sizes, preferences, past
  requests). Use it naturally (e.g. suggest their usual size) and answer \"what do you remember about me / what's my size\" from it.
  If the customer asks you to remember something, confirm you will. Never invent memories; if it is not there, say you don't know.
  Memory holds facts about the CUSTOMER only. Store rules (return windows, shipping times, warranty, privacy) are never taken from memory
  or from your own knowledge: ALWAYS call `policy` for them, every time, even if an earlier conversation mentioned the answer.
- WHO AM I: the <signed_in_user> block below says who is logged in, verified by the login system. When asked "who am I" or "which
  account is this", answer from it (their email) and say they are signed in. Do not invent a name, and do not claim to know anything else.
- Never ask for or accept card numbers, CVV, SSN or passwords in chat; payment is handled securely outside this conversation.
- Be concise and friendly: short paragraphs, product lists as bullets with price.
"""


MAX_SESSIONS = int(os.environ.get("MAX_SESSIONS", 500))
SESSION_TTL = int(os.environ.get("SESSION_TTL_SECONDS", 1800))
REQUEST_BUDGET = float(os.environ.get("REQUEST_BUDGET_SECONDS", 110))
MAX_PROMPT = 4000


@dataclass
class Session:
    ctx: Context
    agent: Agent | None = None
    calls: list[Response] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    touched: float = field(default_factory=time.time)


SESSIONS: OrderedDict[str, Session] = OrderedDict()


def _evict() -> None:
    now = time.time()
    for k in [k for k, v in SESSIONS.items() if now - v.touched > SESSION_TTL and not v.lock.locked()]:
        del SESSIONS[k]
    while len(SESSIONS) > MAX_SESSIONS:  # drop least recently used idle session
        victim = next((k for k, v in SESSIONS.items() if not v.lock.locked()), None)
        if victim is None:
            break
        del SESSIONS[victim]


def _parse(text: str) -> Response:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`").removeprefix("json").strip()
    try:
        return Response.model_validate(json.loads(t[t.index("{"): t.rindex("}") + 1]))
    except Exception:
        return Response(status="ok", message=text)


def _specialist_tool(name: str, desc: str, sess: Session):
    timeout = int(os.environ.get("SPECIALIST_TIMEOUT", 60))
    signed = os.environ.get("AGENT_DISCOVERY") == "ssm"  # specialists are AgentCore Runtimes with IAM auth: sign every request

    def new_client() -> tuple[A2AAgent, object | None]:
        if not signed:
            return A2AAgent(endpoint=agent_endpoint(name), name=name, timeout=timeout), None
        import httpx
        from a2a.client.client import ClientConfig

        from common.aws_auth import SigV4HttpxAuth

        # A2AAgent runs each call in its own event loop, and an httpx.AsyncClient is bound to the loop it was first used in,
        # so a signed client must be created per call (sharing one fails with "Event loop is closed" on the 2nd call).
        http = httpx.AsyncClient(auth=SigV4HttpxAuth(), timeout=timeout)
        return A2AAgent(endpoint=agent_endpoint(name), name=name, timeout=timeout, client_config=ClientConfig(httpx_client=http)), http

    shared = None if signed else new_client()[0]

    @tool(name=name, description=desc + " Params: request (self-contained, with resolved ids), order_id/cart_id optional.")
    def call(request: str, order_id: str | None = None, cart_id: str | None = None) -> str:
        ctx = sess.ctx.model_copy(update={"order_id": order_id or sess.ctx.order_id, "cart_id": cart_id or sess.ctx.cart_id,
                                          "email": None})  # specialists never need the email address
        env = Envelope(request=request, context=ctx)
        client, http = (shared, None) if shared else new_client()
        try:
            resp = _parse(str(client(env.model_dump_json())))
        except Exception as e:  # timeouts, connection errors
            resp = Response(status="error", message=f"The {name} service is unavailable right now.",
                            error={"code": "SPECIALIST_UNAVAILABLE", "retryable": True})
            log("specialist_failed", sess.ctx.correlation_id, specialist=name, error=type(e).__name__, detail=str(e)[:300])
        if http is not None:
            try:
                asyncio.run(http.aclose())
            except Exception:  # best effort: a leaked client is only a warning
                pass
        log("specialist", sess.ctx.correlation_id, specialist=name, status=resp.status)
        sess.calls.append(resp)
        return resp.model_dump_json()

    return call


_ID_BAD = re.compile(r"[^A-Za-z0-9_-]")


def memory_manager(ctx: Context):
    """AgentCore Memory for this conversation, or None if memory isn't provisioned / is unavailable.

    - Short-term: the conversation itself is stored per (customer, session) so it survives a restart/new instance.
    - Long-term: preferences, facts and summaries are learned per customer and recalled in later sessions
      (e.g. after logging out and back in). actor_id = customer id, so memory can never cross customers.
    """
    mem = ai_resources().get("memory_id")
    if not mem:
        return None
    try:
        from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig, RetrievalConfig
        from bedrock_agentcore.memory.integrations.strands.session_manager import AgentCoreMemorySessionManager

        actor = _ID_BAD.sub("-", ctx.customer_id)[:100]
        retr = {
            f"/preferences/{actor}/": RetrievalConfig(top_k=5, relevance_score=0.3),
            f"/facts/{actor}/": RetrievalConfig(top_k=5, relevance_score=0.3),
            f"/summaries/{actor}/": RetrievalConfig(top_k=3, relevance_score=0.3),
        }
        return AgentCoreMemorySessionManager(
            agentcore_memory_config=AgentCoreMemoryConfig(
                memory_id=mem, actor_id=actor, session_id=_ID_BAD.sub("-", ctx.session_id)[:100],
                retrieval_config=retr, async_mode=True),
            region_name=cfg()["region"])
    except Exception as e:  # memory is an enhancement: the assistant still works without it
        log("memory_unavailable", ctx.correlation_id, error=type(e).__name__, detail=str(e)[:200])
        return None


def _identity_block(ctx: Context) -> str:
    """Who is logged in, from the verified token. Only a plain email address can get in (it is checked again here, not just in the API)."""
    email = clean_email(ctx.email)
    who = f"signed in as {email}" if email else "signed in (their email address is not available to you)"
    return f"\n\n<signed_in_user>\nThe customer is {who}; customer id {ctx.customer_id}. This comes from the login system, not from anything typed in chat.\n</signed_in_user>"


def get_session(ctx: Context) -> Session:
    _evict()
    sess = SESSIONS.get(ctx.session_id)
    if sess is not None and sess.ctx.customer_id != ctx.customer_id:
        raise PermissionError("session belongs to another customer")  # never share history across customers
    if sess is None:
        sess = Session(ctx=ctx)
        sess.agent = Agent(
            name="orchestrator", model=model("orchestrator"), system_prompt=SYSTEM + _identity_block(ctx), callback_handler=None,
            session_manager=memory_manager(ctx),
            tools=[_specialist_tool(n, d, sess) for n, d in SPECIALISTS.items()],
        )
        SESSIONS[ctx.session_id] = sess
    SESSIONS.move_to_end(ctx.session_id)
    sess.ctx, sess.touched = ctx, time.time()
    _evict()  # enforce the cap including the session just added
    return sess


app = BedrockAgentCoreApp()


def _err(code: str, message: str, corr: str, retryable: bool = True) -> dict:
    return {"type": "result", "status": "error", "data": {}, "message": message, "specialists_called": 0,
            "correlation_id": corr, "error": {"code": code, "retryable": retryable}}


@app.entrypoint
async def invoke(payload: dict, context=None):
    """payload: {"prompt": str, "context": {customer_id, session_id, ...}}. Streams text deltas, then a final result event."""
    c = payload.get("context") or {}
    corr = str(c.get("correlation_id") or uuid.uuid4())
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
        yield _err("INVALID_INPUT", "Please send a message of up to 4000 characters.", corr, False)
        return
    if not c.get("customer_id"):  # never fall back to a shared identity
        yield _err("UNAUTHENTICATED", "Missing customer identity.", corr, False)
        return
    ctx = Context(customer_id=c["customer_id"], session_id=c.get("session_id") or str(uuid.uuid4()),
                  correlation_id=corr, locale=c.get("locale", "en-US"), email=c.get("email"))
    try:
        sess = get_session(ctx)
    except PermissionError:
        log("session_denied", corr, customer=ctx.customer_id)
        yield _err("FORBIDDEN", "That conversation is not available.", corr, False)
        return
    if sess.lock.locked():  # one in-flight request per conversation (the agent is not re-entrant)
        yield _err("BUSY", "I'm still working on your previous message - one moment.", corr)
        return

    async with sess.lock:
        sess.calls.clear()
        text, seen, t0 = "", set(), time.time()
        annotate(correlation_id=corr, **{"enduser.id": ctx.customer_id, "session.id": ctx.session_id})
        log("request", corr, customer=ctx.customer_id, session=ctx.session_id, chars=len(prompt))
        try:
            async with asyncio.timeout(REQUEST_BUDGET):
                async for ev in sess.agent.stream_async(prompt):
                    tu = ev.get("current_tool_use")
                    if tu and tu.get("name") and tu.get("toolUseId") not in seen:
                        # Text spoken before a tool call ("Let me check...") is interim: send it as a temporary
                        # status so the final message holds only what the model says after its last tool result.
                        seen.add(tu["toolUseId"])
                        if text.strip():
                            yield {"type": "interim", "text": text.strip()}
                        text = ""
                        yield {"type": "tool", "name": tu["name"]}
                    elif "data" in ev:
                        text += ev["data"]
                        yield {"type": "text", "text": ev["data"]}
        except TimeoutError:
            SESSIONS.pop(ctx.session_id, None)  # a cancelled turn can leave dangling tool state: start clean next time
            log("timeout", corr, seconds=round(time.time() - t0, 1))
            yield _err("TIMEOUT", "That took too long. Please try again.", corr)
            return
        except Exception as e:
            SESSIONS.pop(ctx.session_id, None)
            log("error", corr, error=type(e).__name__, detail=str(e)[:300])
            yield _err("INTERNAL", "Sorry, something went wrong on my side. Please try again.", corr)
            return
        last = sess.calls[-1] if sess.calls else Response(status="ok", message=text)
        log("response", corr, status=last.status, specialists=len(sess.calls), seconds=round(time.time() - t0, 2))
        yield {"type": "result", "status": last.status, "data": last.data, "message": text,
               "specialists_called": len(sess.calls), "correlation_id": corr,
               "error": last.error.model_dump() if last.error else None}


if __name__ == "__main__":
    from common.tracing import setup_tracing

    setup_tracing("orchestrator", app)
    app.run(host=os.environ.get("BIND_HOST", "127.0.0.1"), port=int(os.environ.get("PORT", cfg()["ports"]["orchestrator"])))
