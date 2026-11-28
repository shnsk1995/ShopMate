import { CognitoUser, CognitoUserPool, AuthenticationDetails, CognitoUserAttribute } from "amazon-cognito-identity-js";

export interface AppConfig {
  display_name: string; tagline: string; greeting: string;
  auth: { enabled: boolean; user_pool_id: string; client_id: string; region: string };
}
export interface Product { product_id: string; name: string; brand?: string; price: number; image?: string }
export interface CartItem { name: string; size: string; quantity: number; price: number }
export interface ResultData {
  products?: Product[]; cart?: { items?: CartItem[]; total: number }; awaiting_confirmation?: boolean;
  order_id?: string; total?: number; rma_id?: string; refund_amount?: number; handoff?: boolean; ticket_id?: string;
}
export interface ResultEvent {
  type: "result"; status: "ok" | "needs_input" | "error"; message: string; data: ResultData;
  error?: { code: string; retryable?: boolean } | null;
}
export interface SSEEvent { type: string; text?: string; name?: string; [k: string]: unknown }
const API = import.meta.env.VITE_API_URL ?? "";

export async function loadConfig(): Promise<AppConfig> {
  return (await fetch(`${API}/api/config`)).json();
}

// ---------- auth (Cognito, only when the backend reports auth.enabled) ----------
let pool: CognitoUserPool | null = null;
export function initAuth(c: AppConfig["auth"]) {
  if (c.enabled) pool = new CognitoUserPool({ UserPoolId: c.user_pool_id, ClientId: c.client_id });
}
export function currentToken(): Promise<string | null> {
  return new Promise((resolve) => {
    const u = pool?.getCurrentUser();
    if (!u) return resolve(null);
    u.getSession((err: Error | null, s: { isValid(): boolean; getIdToken(): { getJwtToken(): string } } | null) =>
      resolve(!err && s?.isValid() ? s.getIdToken().getJwtToken() : null));
  });
}
export function signIn(email: string, password: string): Promise<void> {
  return new Promise((res, rej) => {
    const u = new CognitoUser({ Username: email, Pool: pool! });
    u.authenticateUser(new AuthenticationDetails({ Username: email, Password: password }), { onSuccess: () => res(), onFailure: rej });
  });
}
export function signUp(email: string, password: string): Promise<void> {
  return new Promise((res, rej) =>
    pool!.signUp(email, password, [new CognitoUserAttribute({ Name: "email", Value: email })], [], (e) => (e ? rej(e) : res())));
}
export function confirmSignUp(email: string, code: string): Promise<void> {
  return new Promise((res, rej) => new CognitoUser({ Username: email, Pool: pool! }).confirmRegistration(code, true, (e) => (e ? rej(e) : res())));
}
export function signOut() { pool?.getCurrentUser()?.signOut(); }

// ---------- chat (SSE over fetch) ----------
export interface Handlers { onText: (t: string) => void; onInterim: (t: string) => void; onTool: (name: string) => void }
export const CHAT_TIMEOUT_MS = 150_000;

export class ChatError extends Error {
  constructor(message: string, public retryable = true, public auth = false) { super(message); }
}

/** Split an SSE buffer into complete JSON events plus the unfinished remainder. Malformed events are skipped. */
export function parseSSE(buf: string): { events: SSEEvent[]; rest: string } {
  const parts = buf.split("\n\n");
  const rest = parts.pop() ?? "";
  const events: SSEEvent[] = [];
  for (const p of parts) {
    if (!p.startsWith("data: ")) continue;
    try { events.push(JSON.parse(p.slice(6))); } catch { /* ignore a corrupt frame instead of killing the chat */ }
  }
  return { events, rest };
}

export async function chat(message: string, sessionId: string, h: Handlers, signal?: AbortSignal): Promise<ResultEvent> {
  const token = await currentToken();
  const timeout = AbortSignal.timeout(CHAT_TIMEOUT_MS);
  const sig = signal ? AbortSignal.any([signal, timeout]) : timeout;
  let res: Response;
  try {
    res = await fetch(`${API}/api/chat`, {
      method: "POST", signal: sig,
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ message, session_id: sessionId }),
    });
  } catch {
    if (signal?.aborted) throw new ChatError("Stopped.", false);
    if (timeout.aborted) throw new ChatError("That took too long.");
    throw new ChatError("Can't reach the assistant. Check your connection.");
  }
  if (res.status === 401) throw new ChatError("Your session expired. Please sign in again.", false, true);
  if (res.status === 429) throw new ChatError("You're sending messages too fast. Wait a few seconds.");
  if (res.status === 422) throw new ChatError("That message can't be sent (empty or too long).", false);
  if (!res.ok || !res.body) throw new ChatError(`The assistant had a problem (${res.status}).`);
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "", result: ResultEvent | null = null;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      const parsed = parseSSE(buf + dec.decode(value, { stream: true }));
      buf = parsed.rest;
      for (const ev of parsed.events) {
        if (ev.type === "text") h.onText(ev.text ?? "");
        else if (ev.type === "interim") h.onInterim(ev.text ?? "");
        else if (ev.type === "tool") h.onTool(ev.name ?? "");
        else if (ev.type === "result") result = ev as unknown as ResultEvent;
      }
    }
  } catch {
    if (signal?.aborted) throw new ChatError("Stopped.", false);
    throw new ChatError(timeout.aborted ? "That took too long." : "The connection dropped mid-reply.");
  }
  if (!result) throw new ChatError("The reply was cut off.");
  return result;
}
