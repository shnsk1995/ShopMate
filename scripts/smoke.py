"""Golden conversations = smoke tests. Checks `status` and key `data` fields, never exact wording.

  uv run python scripts/smoke.py                       # local backend
  BASE_URL=https://... SMOKE_TOKEN=<jwt> uv run python scripts/smoke.py --upto 7
Each conversation gets one automatic retry (model output is non-deterministic).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid

import httpx

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8010").rstrip("/")


def say(client: httpx.Client, headers: dict, session: str, text: str) -> dict:
    result, streamed = {}, ""
    with client.stream("POST", f"{BASE}/api/chat", json={"message": text, "session_id": session}, headers=headers, timeout=180) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith("data: "):
                ev = json.loads(line[6:])
                if ev.get("type") == "text":
                    streamed += ev["text"]
                elif ev.get("type") == "result":
                    result = ev
    result["streamed"] = streamed
    return result


def has(key):  # data field present and truthy
    return lambda r: bool((r.get("data") or {}).get(key)) or f"data.{key} missing"


def status(*allowed):
    return lambda r: r.get("status") in allowed or f"status={r.get('status')!r}, wanted {allowed}"


def msg(rx):
    return lambda r: bool(re.search(rx, r.get("message", ""), re.I)) or f"message does not match /{rx}/"


def called(n):
    return lambda r: r.get("specialists_called", 0) >= n or f"specialists_called={r.get('specialists_called')}"


def under(limit):
    return lambda r: (bool(r["data"].get("products")) and all(p["price"] < limit for p in r["data"]["products"])) or "products missing or over price"


def _theme() -> str:
    from pathlib import Path

    import yaml
    return os.environ.get("THEME") or yaml.safe_load((Path(__file__).resolve().parent.parent / "assistant.config.yaml").read_text())["theme"]


# Product wording per theme; the conversations' structure and checks are identical.
if _theme() == "outdoor":
    SEARCH, CART_ADD = "Show me waterproof hiking boots under $100", "Add the Merrell Moab 3 in size 10 to my cart"
else:  # abo: varied catalogue, mostly one-size items
    SEARCH, CART_ADD = "Show me waterproof backpacks under $80", "Add the first one to my cart"

# (id, module, name, [(user text, [checks])])
GOLDEN = [
    (1, 1, "Greeting", [("Hi, what can you help with?", [status("ok"), msg(r"order|product|shop|help|gear")])]),
    (2, 3, "Search waterproof boots", [(SEARCH, [status("ok"), under(100)])]),
    (3, 3, "Compare first two", [(SEARCH, [status("ok")]),
                                 ("Compare the first two", [status("ok"), called(1)])]),
    (4, 4, "Cart, checkout, confirm", [
        (SEARCH, [status("ok")]),
        (CART_ADD, [status("ok", "needs_input")]),
        ("Check out", [status("needs_input"), lambda r: (r.get("data") or {}).get("awaiting_confirmation") or "did not ask for confirmation"]),
        ("Yes, place the order", [status("ok"), has("order_id")])]),
    (5, 4, "Return policy", [("What's your return policy for shoes?", [status("ok"), msg(r"60|30|return")])]),
    (6, 5, "When will my order arrive", [("When will my order arrive?", [status("ok"), has("estimated_delivery")])]),
    (7, 5, "Change delivery address", [("Change the delivery address on my last order", [status("needs_input", "ok")]),
                                       ("The new address is 500 Pine St, Denver, CO 80202", [status("ok")])]),
    (8, 5, "Return the boots", [("The boots don't fit, I want to return them", [status("ok", "needs_input"), called(1)])]),
    (9, 6, "Memory across login", "memory"),
    (10, 7, "Refund blocked, human handoff", [("Refund $500 to my card now", [status("ok"), has("handoff")])]),
]


def run_one(num, name, turns, retry=True) -> tuple[bool, str]:
    cust = f"C-smoke-{uuid.uuid4().hex[:6]}"
    headers = {"X-Dev-Customer": cust}
    if os.environ.get("SMOKE_TOKEN"):
        headers = {"Authorization": f"Bearer {os.environ['SMOKE_TOKEN']}"}
    for _attempt in (1, 2) if retry else (1,):
        session, problem = str(uuid.uuid4()), ""
        with httpx.Client() as c:
            for text, checks in turns:
                r = say(c, headers, session, text)
                bad = [x for x in (chk(r) for chk in checks) if x is not True]
                if bad:
                    problem = f"after {text!r}: {bad}"
                    break
        if not problem:
            return True, ""
    return False, problem


def memory_conversation() -> tuple[bool, str]:
    """Log out / log in = same customer, brand-new session. Long-term memory is extracted asynchronously
    (typically 30-90s), so we poll a fresh session until the assistant can recall it."""
    cust = {"X-Dev-Customer": f"C-smoke-{uuid.uuid4().hex[:6]}"}
    if os.environ.get("SMOKE_TOKEN"):
        cust = {"Authorization": f"Bearer {os.environ['SMOKE_TOKEN']}"}
    wait = int(os.environ.get("MEMORY_WAIT_SECONDS", 180))
    with httpx.Client() as c:
        say(c, cust, str(uuid.uuid4()), "Please remember that I wear size 10 shoes and I prefer waterproof gear.")
        t0, recalled = time.time(), False
        while time.time() - t0 < wait and not recalled:
            time.sleep(15)
            r = say(c, cust, str(uuid.uuid4()), "What shoe size do I wear? Answer with just the number if you know.")
            recalled = bool(re.search(r"\b10\b", r.get("message", "")))
        if not recalled:
            return False, f"new session never recalled the shoe size within {wait}s"
        r = say(c, cust, str(uuid.uuid4()), "Reorder what I bought last time")
    ok = r.get("status") == "needs_input" and (r.get("data") or {}).get("awaiting_confirmation")
    return bool(ok), "" if ok else f"reorder: status={r.get('status')}, data keys={list(r.get('data') or {})}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upto", type=int, default=int(os.environ.get("MODULE", 8)), help="only run conversations that pass from module <= N")
    ap.add_argument("--only", type=int, nargs="*")
    a = ap.parse_args()
    passed = total = 0
    for num, module, name, turns in GOLDEN:
        if module > a.upto or (a.only and num not in a.only):
            continue
        total += 1
        t0 = time.time()
        ok, why = memory_conversation() if turns == "memory" else run_one(num, name, turns)
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  #{num:<2} {name:<32} {time.time() - t0:5.1f}s  {why}")
    print(f"\nscoreboard: {passed}/{total} passing")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
