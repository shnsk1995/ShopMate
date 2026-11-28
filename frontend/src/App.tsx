import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { AppConfig, CartItem, ChatError, Product, ResultEvent, chat, confirmSignUp, currentToken, initAuth, loadConfig, signIn, signOut, signUp } from "./api";

type OrbState = "idle" | "thinking" | "speaking";
interface Msg { role: "user" | "assistant"; text: string; steps?: string[]; result?: ResultEvent; error?: { retry?: string } }

const TOOL_LABEL: Record<string, string> = {
  product_search: "Searching the catalog…", orders: "Checking your cart and orders…", policy: "Looking up store policy…",
  shipping: "Checking shipping details…", support: "Contacting support…",
};
const newSession = () => crypto.randomUUID();
const money = (n: unknown) => `$${Number(n).toFixed(2)}`;

const SUGGESTIONS = [
  { ic: "🥾", t: "Find gear", s: "Waterproof hiking boots under $100", q: "Show me waterproof hiking boots under $100" },
  { ic: "🛒", t: "Build my cart", s: "Add items and check out in chat", q: "I'd like to buy a daypack. What do you recommend?" },
  { ic: "📦", t: "Track an order", s: "Where is my latest order?", q: "When will my order arrive?" },
  { ic: "↩️", t: "Returns & policies", s: "How do returns work for shoes?", q: "What's your return policy for shoes?" },
];
const SHORTCUTS = [
  { ic: "🔎", t: "Browse products", q: "What kinds of products do you have?" },
  { ic: "📦", t: "Track my order", q: "When will my order arrive?" },
  { ic: "📍", t: "Change delivery address", q: "Change the delivery address on my last order" },
  { ic: "↩️", t: "Start a return", q: "I want to return an item from my last order" },
  { ic: "📜", t: "Return policy", q: "What's your return policy?" },
  { ic: "🚚", t: "Shipping options", q: "What shipping options do you offer?" },
];
const HUES = [215, 262, 190, 330, 150, 25];

function Orb({ state = "idle", size = "md" }: { state?: OrbState; size?: "sm" | "md" | "xl" }) {
  return <div className={`orb ${size} ${state}`} aria-hidden><span className="glow" /><span className="ring" /><span className="core" /></div>;
}

function Cards({ r, onSend, busy }: { r: ResultEvent; onSend: (t: string) => void; busy: boolean }) {
  const d = r.data ?? {};
  if (d.awaiting_confirmation && d.cart) {
    return (
      <div className="card confirm">
        <h4>🛒 Review your order</h4>
        <ul>{(d.cart.items ?? []).map((i: CartItem, k: number) => (
          <li key={k}><span>{i.name}<small>Size {i.size} · Qty {i.quantity}</small></span><b>{money(i.price * i.quantity)}</b></li>))}</ul>
        <div className="total"><span>Total</span><b>{money(d.cart.total)}</b></div>
        <div className="actions">
          <button className="btn" disabled={busy} onClick={() => onSend("Yes, place the order")}>Place order</button>
          <button className="btn ghost" disabled={busy} onClick={() => onSend("No, don't place it")}>Cancel</button>
        </div>
      </div>
    );
  }
  if (d.order_id && d.total != null)
    return <div className="card ok"><h4>✓ Order {d.order_id} confirmed</h4><div className="total"><span>Total charged</span><b>{money(d.total)}</b></div>
      <div className="actions"><button className="btn ghost sm" disabled={busy} onClick={() => onSend("When will my order arrive?")}>Track delivery</button></div></div>;
  if (Array.isArray(d.products) && d.products.length)
    return (
      <div className="grid">
        {d.products.map((p: Product, i: number) => (
          <div className="pcard" key={p.product_id}>
            <div className="pimg" style={{ background: `linear-gradient(135deg, hsl(${HUES[i % 6]} 70% 45%), hsl(${(HUES[i % 6] + 40) % 360} 75% 58%))` }}>
              {p.image ? <img src={p.image} alt={p.name} loading="lazy" onError={(e) => { e.currentTarget.style.display = "none"; }} /> : String(p.brand ?? p.name)[0]}</div>
            <div className="pbody">
              <span className="pbrand">{p.brand}</span><span className="pname">{p.name}</span><span className="pprice">{money(p.price)}</span>
              <div className="pactions">
                <button className="btn sm" disabled={busy} onClick={() => onSend(`Add the ${p.name} to my cart`)}>Add to cart</button>
                <button className="btn ghost sm" disabled={busy} onClick={() => onSend(`Tell me more about the ${p.name}`)}>Details</button>
              </div>
            </div>
          </div>))}
      </div>
    );
  if (d.rma_id) return <div className="card ok"><h4>↩️ Return {d.rma_id} started</h4><div className="total"><span>Refund on receipt</span><b>{money(d.refund_amount ?? 0)}</b></div></div>;
  if (d.handoff) return <div className="card"><h4>🧑‍💼 A human agent will follow up</h4><small>Ticket {d.ticket_id}</small></div>;
  return null;
}

function Login({ conf, onDone }: { conf: AppConfig; onDone: () => void }) {
  const [mode, setMode] = useState<"in" | "up" | "confirm">("in");
  const [email, setEmail] = useState(""), [pw, setPw] = useState(""), [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const go = async () => {
    setErr("");
    try {
      if (mode === "in") { await signIn(email, pw); onDone(); }
      else if (mode === "up") { await signUp(email, pw); setMode("confirm"); }
      else { await confirmSignUp(email, code); await signIn(email, pw); onDone(); }
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <div className="card login">
      <div className="orbwrap"><Orb size="xl" /></div>
      <h3>{conf.display_name}</h3>
      <small>{mode === "in" ? "Sign in to continue" : mode === "up" ? "Create your account" : "Enter the code we emailed you"}</small>
      <input placeholder="Email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
      {mode !== "confirm" ? <input placeholder="Password" type="password" value={pw} onChange={(e) => setPw(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()} />
        : <input placeholder="Verification code" value={code} onChange={(e) => setCode(e.target.value)} />}
      {err && <p className="err">{err}</p>}
      <button className="btn" onClick={go}>{mode === "in" ? "Sign in" : mode === "up" ? "Sign up" : "Confirm"}</button>
      {mode !== "confirm" && <a onClick={() => setMode(mode === "in" ? "up" : "in")}>{mode === "in" ? "New here? Create an account" : "Have an account? Sign in"}</a>}
    </div>
  );
}

export default function App() {
  const [conf, setConf] = useState<AppConfig | null>(null);
  const [authed, setAuthed] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [orb, setOrb] = useState<OrbState>("idle");
  const [menu, setMenu] = useState(false);
  const [session, setSession] = useState(newSession);
  const endRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const busy = orb !== "idle";

  useEffect(() => {
    loadConfig().then(async (c) => {
      initAuth(c.auth); setConf(c); document.title = c.display_name;
      setAuthed(!c.auth.enabled || !!(await currentToken()));
    });
  }, []);
  useEffect(() => endRef.current?.scrollIntoView({ behavior: "smooth" }), [msgs]);

  const reset = () => { setMsgs([]); setSession(newSession()); setMenu(false); };

  const send = async (text: string) => {
    if (!text.trim() || busy) return;
    setInput(""); setMenu(false); setOrb("thinking");
    // a retry replaces the failed exchange instead of stacking another copy under it
    setMsgs((m) => [...m.filter((x) => !x.error), { role: "user", text }, { role: "assistant", text: "", steps: [] }]);
    const patch = (f: (m: Msg) => Msg) => setMsgs((all) => all.map((m, i) => (i === all.length - 1 ? f(m) : m)));
    const ctl = new AbortController();
    abortRef.current = ctl;
    try {
      const addStep = (t: string) => patch((m) => ({ ...m, steps: [...(m.steps ?? []).filter((x) => x !== t), t] }));
      const r = await chat(text, session, {
        onText: (t) => { setOrb("speaking"); patch((m) => ({ ...m, text: m.text + t })); },
        // text said before a tool call is temporary: move it from the answer into the status lines
        onInterim: (t) => { setOrb("thinking"); patch((m) => ({ ...m, text: "", steps: [...(m.steps ?? []), t] })); },
        onTool: (n) => { setOrb("thinking"); addStep(TOOL_LABEL[n] ?? `Working on it (${n})…`); },
      }, ctl.signal);
      const failed = r.status === "error";
      patch((m) => ({ ...m, text: r.message || m.text, steps: undefined, result: failed ? undefined : r,
        error: failed && r.error?.retryable ? { retry: text } : undefined }));
    } catch (e) {
      const ce = e instanceof ChatError ? e : new ChatError("Something went wrong.");
      patch((m) => ({ ...m, text: ce.message, steps: undefined, error: ce.retryable ? { retry: text } : {} }));
      if (ce.auth) setAuthed(false);
    } finally {
      abortRef.current = null;
      setOrb("idle");
    }
  };
  const stop = () => abortRef.current?.abort();

  if (!conf) return <div className="center"><Orb size="xl" state="thinking" /></div>;
  if (!authed) return <div className="center"><Login conf={conf} onDone={() => setAuthed(true)} /></div>;

  const empty = msgs.length === 0;
  return (
    <div className="shell">
      <aside className={`side ${menu ? "open" : ""}`}>
        <div className="brand"><Orb size="md" state={orb} /><div><h1>{conf.display_name}</h1><small>{conf.tagline}</small></div></div>
        <button className="newchat" onClick={reset}>＋ New conversation</button>
        <h5>Quick actions</h5>
        <nav className="nav">{SHORTCUTS.map((s) => <button key={s.t} disabled={busy} onClick={() => send(s.q)}><span className="ic">{s.ic}</span>{s.t}</button>)}</nav>
        <div className="spacer" />
        <div className="perks"><span>🚚 <b>Free shipping</b> over $75</span><span>↩️ <b>30-day</b> easy returns</span><span>🔒 Secure checkout in chat</span></div>
        {conf.auth.enabled && <div className="user"><span className="avatar">U</span>Signed in<button onClick={() => { signOut(); setAuthed(false); reset(); }}>Sign out</button></div>}
      </aside>

      <section className="main">
        <div className="topbar">
          <button className="menu" onClick={() => setMenu(!menu)} aria-label="Menu">☰</button>
          <div><h2>Shopping assistant</h2><small>Browse, order, track and get support — all in conversation</small></div>
          <span className="pill"><i className={`dot ${busy ? "busy" : ""}`} />{orb === "thinking" ? "Working on it…" : orb === "speaking" ? "Responding…" : "Online"}</span>
        </div>

        <div className="scroll">
          <div className="thread">
            {empty && (
              <div className="hero">
                <Orb size="xl" state={orb} />
                <h3>How can I help you today?</h3>
                <p>{conf.greeting}</p>
                <div className="suggest">{SUGGESTIONS.map((s) => (
                  <button key={s.t} className="sg" disabled={busy} onClick={() => send(s.q)}><span className="ic">{s.ic}</span><b>{s.t}</b><span>{s.s}</span></button>))}
                </div>
              </div>)}
            {msgs.map((m, i) => (
              <div key={i} className={`row-msg ${m.role}`}>
                {m.role === "assistant" && <Orb size="sm" state={i === msgs.length - 1 ? orb : "idle"} />}
                <div className="col">
                  {m.steps && m.steps.length > 0 && !m.text && (
                    <div className="steps">{m.steps.map((t, k) => (
                      <div key={k} className={`step ${k === m.steps!.length - 1 ? "live" : "done"}`}><i />{t}</div>))}</div>)}
                  {(m.text || !m.steps?.length) && (
                    <div className="bubble">{m.text ? <ReactMarkdown>{m.text}</ReactMarkdown> : <span className="typing"><i /><i /><i /></span>}</div>)}
                  {m.result && <Cards r={m.result} onSend={send} busy={busy} />}
                  {m.error?.retry && <div><button className="btn ghost sm" disabled={busy} onClick={() => send(m.error!.retry!)}>↻ Try again</button></div>}
                </div>
              </div>))}
            <div ref={endRef} />
          </div>
        </div>

        <div className="composer">
          <form onSubmit={(e) => { e.preventDefault(); send(input); }}>
            <input value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask about products, orders, shipping, returns…" maxLength={2000} autoFocus />
            {busy ? <button type="button" className="btn stop" onClick={stop}>■ Stop</button> : <button className="btn" disabled={!input.trim()}>Send ↑</button>}
          </form>
          <div className="hint">AI-generated answers can be wrong — review order details before confirming. Catalog data: Amazon Berkeley Objects (CC BY 4.0, © Amazon.com); prices and stock are simulated.</div>
        </div>
      </section>
    </div>
  );
}
