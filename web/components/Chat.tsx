"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { createSession, getContext, getMessages, patchContext, streamChat } from "@/lib/api";
import { Card, Message, SSEEvent, TripContext } from "@/lib/types";
import CardRenderer from "./Cards";
import TripPanel from "./TripPanel";

const CARD_EVENTS = new Set(["flight_card", "hotel_card", "transfer_card", "car_card", "activity_card", "itinerary_card", "ground_choice_card", "booking_card"]);
const EXAMPLES = [
  { label: "Tokyo trip", text: "Find flights from SFO to Tokyo June 15-20 2025 and a 4-star hotel in Shinjuku for 2 adults." },
  { label: "Iceland road trip", text: "Plan a 10-day road trip around Iceland with flights from Boston, starting 2025-07-01." },
  { label: "Family Orlando", text: "We're a family of 4 with 5 suitcases going to Orlando for 6 days from 2025-06-10 to 2025-06-16 — do we need a car or transfers?" },
];

export default function Chat() {
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [context, setContext] = useState<TripContext | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [ready, setReady] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const lastRequestRef = useRef<{ text: string; action?: any } | null>(null);

  const refreshContext = useCallback(async (sid: string) => {
    try { const r = await getContext(sid); setContext(r.trip_context); } catch {}
  }, []);

  const loadSession = useCallback(async () => {
    setReady(false); setError(null);
    let sid = typeof window !== "undefined" ? localStorage.getItem("voyage_session_id") : null;
    try {
      if (sid) {
        const [ctxRes, msgRes] = await Promise.all([getContext(sid), getMessages(sid)]);
        setSessionId(sid); setContext(ctxRes.trip_context);
        setMessages((msgRes.messages || []).filter(m => !m.text?.startsWith("[action:")));
        setReady(true); return;
      }
    } catch { sid = null; }
    try {
      const res = await createSession();
      localStorage.setItem("voyage_session_id", res.session_id);
      setSessionId(res.session_id);
      setContext(res.trip_context);
      setMessages([{ message_id: res.greeting.message_id, role: "assistant", text: res.greeting.text, cards: [], suggestions: res.greeting.suggestions }]);
      setReady(true);
    } catch (e: any) {
      setError("Can't reach the travel service. Is the backend running on " + (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000") + "?");
      setReady(true);
    }
  }, []);

  useEffect(() => { loadSession(); }, [loadSession]);
  useEffect(() => { bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages, busy]);
  useEffect(() => { if (toast) { const t = setTimeout(() => setToast(null), 3000); return () => clearTimeout(t); } }, [toast]);

  const newTrip = async () => {
    abortRef.current?.abort();
    localStorage.removeItem("voyage_session_id");
    setMessages([]); setContext(null); setSessionId(null); setError(null);
    await loadSession();
  };

  const send = useCallback(async (text: string, action?: any) => {
    if (!sessionId || busy) return;
    const trimmed = (text || "").trim();
    if (!trimmed && !action) return;
    lastRequestRef.current = { text: trimmed, action };
    setError(null); setBusy(true); setInput("");
    const localAssistantId = "local-" + Date.now();
    if (trimmed) {
      setMessages(prev => [...prev, { message_id: "u-" + Date.now(), role: "user", text: trimmed, cards: [] }]);
    }
    setMessages(prev => [...prev, { message_id: localAssistantId, role: "assistant", text: "", cards: [], suggestions: [], clarification: null }]);
    const controller = new AbortController(); abortRef.current = controller;
    let textAcc = "";
    const cardsAcc: Card[] = [];
    let finished = false;
    try {
      await streamChat(sessionId, { message: trimmed, action, client_message_id: "c_" + Date.now() }, (eventName, ev: SSEEvent) => {
        if (ev.type === "delta") {
          textAcc += ev.text || "";
          setMessages(prev => prev.map(m => m.message_id === localAssistantId ? { ...m, text: textAcc } : m));
        } else if (CARD_EVENTS.has(ev.type) && ev.card) {
          cardsAcc.push(ev.card);
          setMessages(prev => prev.map(m => m.message_id === localAssistantId ? { ...m, cards: [...cardsAcc], text: textAcc } : m));
        } else if (ev.type === "clarification") {
          setMessages(prev => prev.map(m => m.message_id === localAssistantId ? { ...m, clarification: { question: ev.question || "", options: ev.options || [] } } : m));
        } else if (ev.type === "suggestions") {
          setMessages(prev => prev.map(m => m.message_id === localAssistantId ? { ...m, suggestions: ev.items || [] } : m));
        } else if (ev.type === "slot_update") {
          const d = ev.path?.split("."); if (d?.length === 2 && ev.new) {
            setContext(prev => prev ? { ...prev, [d[0]]: { ...(prev as any)[d[0]], [d[1]]: ev.new } } : prev);
          }
        } else if (ev.type === "invalidation") {
          setContext(prev => {
            if (!prev) return prev;
            const results = { ...prev.results };
            for (const c of ev.categories || []) results[c] = { ...(results[c] || {}), status: "stale" };
            return { ...prev, results };
          });
        } else if (ev.type === "error") {
          setError(ev.message || "Something went wrong.");
        } else if (ev.type === "done") {
          finished = true;
        }
      }, controller.signal);
      if (!textAcc && !cardsAcc.length && !finished) {
        setMessages(prev => prev.map(m => m.message_id === localAssistantId ? { ...m, text: m.text || "I didn't catch that — could you rephrase?" } : m));
      }
      await refreshContext(sessionId);
      try {
        const msgRes = await getMessages(sessionId);
        const serverMsgs = (msgRes.messages || []).filter(m => !m.text?.startsWith("[action:"));
        if (serverMsgs.length) setMessages(serverMsgs);
      } catch {}
    } catch (e: any) {
      if (e?.name === "AbortError") return;
      setError(e?.message || "Connection lost. Check the backend and try again.");
      setMessages(prev => prev.map(m => m.message_id === localAssistantId ? { ...m, text: m.text || "I couldn't finish that request. Please try again.", cards: m.cards?.length ? m.cards : cardsAcc } : m));
    } finally {
      setBusy(false); abortRef.current = null;
      setTimeout(() => textareaRef.current?.focus(), 30);
    }
  }, [sessionId, busy, refreshContext]);

  const onAction = useCallback((action: any) => {
    if (!action) return;
    if (action.type === "quick_reply") { send(action.text || ""); return; }
    send("", action);
  }, [send]);

  const onSelect = useCallback((category: string, optionId: string) => {
    setToast("Selecting option…");
    send("", { type: "select_option", category, option_id: optionId });
  }, [send]);

  const onPatch = useCallback(async (ops: { op: string; path: string; value?: any }[]) => {
    if (!sessionId || !context || busy) return;
    setBusy(true); setError(null);
    try {
      const res: any = await patchContext(sessionId, context.revision, ops);
      setContext(res.trip_context);
      if (res.follow_up_prompt) {
        setMessages(prev => [...prev, { message_id: "p-" + Date.now(), role: "assistant", text: res.follow_up_prompt, cards: [], suggestions: res.invalidated?.length ? [{ label: "Refresh all", action: { type: "refresh", categories: res.invalidated } }, { label: "Not now", action: { type: "quick_reply", text: "Not now" } }] : [] }]);
      }
      setToast("Trip details updated");
    } catch (e: any) {
      if (e?.code === "revision_conflict") {
        if (e.details) setContext(e.details);
        setError("Trip details changed elsewhere — I refreshed them. Please try again.");
      } else setError(e?.message || "Couldn't update trip details.");
    } finally { setBusy(false); }
  }, [sessionId, context, busy]);

  const visibleMessages = messages.filter(m => !(m.role === "user" && m.text?.startsWith("[action:")));
  const showExamples = ready && visibleMessages.length <= 1 && !busy;

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); }
  };
  const autoGrow = (el: HTMLTextAreaElement) => {
    el.style.height = "auto"; el.style.height = Math.min(el.scrollHeight, 120) + "px";
  };

  return (
    <div className="min-h-screen flex justify-center bg-[#eef1f4]">
      <div className="w-full max-w-[500px] h-screen flex flex-col bg-[#f8fafc] shadow-xl sm:shadow-2xl relative overflow-hidden">
        <header className="shrink-0 flex items-center justify-between px-4 py-3 bg-white border-b border-slate-200">
          <div className="flex items-center gap-2.5">
            <div className="h-8 w-8 rounded-xl bg-brand-600 text-white flex items-center justify-center text-sm font-bold">V</div>
            <div>
              <h1 className="text-base font-bold leading-tight text-slate-900">Voyage</h1>
              <p className="text-[11px] text-slate-500 leading-tight">AI travel concierge · demo</p>
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <button onClick={() => setPanelOpen(true)} className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-semibold text-slate-700 active:bg-slate-100">Trip details</button>
            <button onClick={newTrip} className="rounded-lg bg-slate-100 px-2.5 py-1.5 text-xs font-semibold text-slate-700 active:bg-slate-200">New</button>
          </div>
        </header>

        {error && (
          <div role="alert" className="mx-3 mt-2 rounded-xl bg-red-50 border border-red-200 px-3 py-2 text-xs text-red-700 flex justify-between gap-2 items-start">
            <span>{error}</span>
            <div className="flex gap-1.5 shrink-0">
              <button onClick={() => { const r = lastRequestRef.current; if (r && !busy) send(r.text, r.action); }} disabled={busy} className="rounded bg-red-600 text-white px-2 py-0.5 text-[10px] font-semibold disabled:opacity-50">Retry</button>
              <button onClick={() => setError(null)} aria-label="Dismiss error" className="font-bold px-1">×</button>
            </div>
          </div>
        )}
        {toast && <div className="absolute top-16 left-1/2 -translate-x-1/2 z-30 rounded-full bg-slate-900/85 text-white text-xs px-3 py-1.5">{toast}</div>}

        <main className="flex-1 overflow-y-auto px-3 py-3 space-y-3" aria-live="polite">
          {!ready && <div className="flex justify-center py-10"><div className="h-6 w-6 border-2 border-slate-300 border-t-brand-600 rounded-full animate-spin" /></div>}
          {showExamples && (
            <div className="pt-2">
              <p className="text-xs text-slate-500 mb-2">Try one of these — I&apos;ll route your request to the right travel agent:</p>
              <div className="flex flex-wrap gap-2">{EXAMPLES.map(ex => (
                <button key={ex.label} disabled={busy} onClick={() => send(ex.text)} className="rounded-full border border-brand-200 bg-white px-3 py-1.5 text-xs font-medium text-brand-700 active:bg-brand-50">{ex.label}</button>
              ))}</div>
            </div>
          )}
          {visibleMessages.map((m, mi) => {
            const isLast = mi === visibleMessages.length - 1;
            return (
              <div key={m.message_id || mi} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}>
                <div className={`max-w-[88%] rounded-2xl px-3 py-2 text-sm leading-relaxed whitespace-pre-wrap break-words ${m.role === "user" ? "bg-brand-600 text-white rounded-br-md" : "bg-white text-slate-800 border border-slate-200 rounded-bl-md shadow-sm"}`}>
                  {m.text || (m.role === "assistant" && busy && isLast ? "" : m.text)}
                  {m.role === "assistant" && busy && isLast && !m.text && !m.cards?.length && (
                    <span className="inline-flex items-center gap-1.5 text-slate-400"><span className="h-1.5 w-1.5 rounded-full bg-slate-400 animate-bounce" /><span className="h-1.5 w-1.5 rounded-full bg-slate-400 animate-bounce [animation-delay:120ms]" /><span className="h-1.5 w-1.5 rounded-full bg-slate-400 animate-bounce [animation-delay:240ms]" /></span>
                  )}
                  {m.role === "assistant" && m.intents && m.intents.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">{m.intents.map(i => <span key={i} className="rounded bg-slate-100 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-slate-500">{i.replace("_", " ")}</span>)}</div>
                  )}
                </div>
                {m.cards && m.cards.length > 0 && (
                  <div className="w-full mt-2 space-y-2">
                    {m.cards.map((c, ci) => {
                      const cat = c.category;
                      const resStale = cat && cat !== "booking" && cat !== "ground" && (context?.results as any)?.[cat]?.status === "stale";
                      const stale = c.status === "stale" || !!resStale;
                      return <CardRenderer key={c.card_id || ci} card={c} stale={stale} busy={busy} onSelect={onSelect} onAction={onAction} />;
                    })}
                  </div>
                )}
                {m.clarification && (
                  <div className="w-full mt-2 rounded-xl bg-amber-50 border border-amber-200 p-2.5">
                    <div className="text-xs font-semibold text-amber-800">{m.clarification.question}</div>
                    {m.clarification?.options && m.clarification.options.length > 0 && <div className="flex flex-wrap gap-1.5 mt-1.5">{m.clarification.options.map((o: any, i: number) => (
                      <button key={i} disabled={busy} onClick={() => send(o.value || o.label)} className="rounded-full bg-white border border-amber-300 px-2.5 py-1 text-xs text-amber-800">{o.label}</button>
                    ))}</div>}
                  </div>
                )}
                {m.suggestions && m.suggestions.length > 0 && !busy && (
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    {m.suggestions.map((s: any, si: number) => (
                      <button key={si} disabled={busy} onClick={() => s.action ? onAction(s.action) : send(s.label)} className="rounded-full border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 active:bg-slate-100">{s.label}</button>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
          <div ref={bottomRef} className="h-1" />
        </main>

        <div className="shrink-0 border-t border-slate-200 bg-white px-3 pt-2 safe-bottom">
          <div className="flex items-end gap-2">
            <textarea ref={textareaRef} value={input} disabled={!ready || busy} onChange={e => { setInput(e.target.value); autoGrow(e.target); }} onKeyDown={onKeyDown} rows={1} placeholder={busy ? "Planning your trip…" : "Message Voyage…"} aria-label="Message Voyage" className="flex-1 resize-none rounded-2xl border border-slate-300 bg-slate-50 px-3 py-2.5 text-sm outline-none focus:border-brand-500 focus:bg-white disabled:opacity-60 min-h-[44px] max-h-[120px]" />
            <button disabled={!ready || busy || !input.trim()} onClick={() => send(input)} aria-label="Send message" className="h-11 w-11 shrink-0 rounded-full bg-brand-600 text-white font-bold flex items-center justify-center active:bg-brand-700 disabled:opacity-40">
              {busy ? <span className="h-4 w-4 border-2 border-white/40 border-t-white rounded-full animate-spin" /> : "↑"}
            </button>
          </div>
          <p className="text-center text-[10px] text-slate-400 pt-1 pb-1">Demo only — no real bookings or charges. Prices are simulated.</p>
        </div>

        <TripPanel open={panelOpen} onClose={() => setPanelOpen(false)} context={context} busy={busy} onAction={onAction} onPatch={onPatch} />
      </div>
    </div>
  );
}
