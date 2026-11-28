import { describe, expect, it } from "vitest";
import { parseSSE } from "./api";

describe("parseSSE", () => {
  it("returns complete events and keeps the partial remainder", () => {
    const { events, rest } = parseSSE('data: {"type":"text","text":"hi"}\n\ndata: {"type":"res');
    expect(events).toEqual([{ type: "text", text: "hi" }]);
    expect(rest).toBe('data: {"type":"res');
  });
  it("completes an event split across chunks", () => {
    const a = parseSSE('data: {"type":"result",');
    const b = parseSSE(a.rest + '"status":"ok"}\n\n');
    expect(b.events).toEqual([{ type: "result", status: "ok" }]);
  });
  it("skips malformed frames and non-data lines without throwing", () => {
    const { events } = parseSSE('data: {bad json}\n\n: keepalive\n\ndata: {"type":"tool","name":"orders"}\n\n');
    expect(events).toEqual([{ type: "tool", name: "orders" }]);
  });
});
