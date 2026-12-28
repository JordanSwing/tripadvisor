import { Card, Message, SSEEvent, TripContext } from "./types";

export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

async function jfetch<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { ...options, headers: { "Content-Type": "application/json", ...(options?.headers || {}) } });
  if (!res.ok) {
    let detail: any = null;
    try { detail = await res.json(); } catch {}
    const err = new Error(detail?.error?.message || `Request failed (${res.status})`) as Error & { code?: string; details?: any; status?: number };
    err.code = detail?.error?.code; err.details = detail?.error?.details; err.status = res.status;
    throw err;
  }
  return res.json();
}

export async function createSession(): Promise<{ session_id: string; greeting: any; trip_context: TripContext }> {
  return jfetch("/api/v1/sessions", { method: "POST", body: JSON.stringify({ v: 1, client_timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", locale: "en-US" }) });
}
export async function getMessages(sessionId: string): Promise<{ messages: Message[] }> {
  return jfetch(`/api/v1/sessions/${sessionId}/messages?limit=100`);
}
export async function getContext(sessionId: string): Promise<{ trip_context: TripContext }> {
  return jfetch(`/api/v1/sessions/${sessionId}/context`);
}
export async function patchContext(sessionId: string, baseRevision: number, ops: { op: string; path: string; value?: any }[]): Promise<any> {
  return jfetch<any>(`/api/v1/sessions/${sessionId}/context`, { method: "PATCH", body: JSON.stringify({ v: 1, base_revision: baseRevision, ops }) });
}
export async function streamChat(
  sessionId: string,
  payload: { message?: string; action?: any; client_message_id?: string },
  onEvent: (eventName: string, data: SSEEvent) => void,
  signal?: AbortSignal,
) {
  const res = await fetch(`${API_BASE}/api/v1/chat/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ v: 1, session_id: sessionId, message: payload.message || "", action: payload.action || null, client_message_id: payload.client_message_id }),
    signal,
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try { const d = await res.json(); msg = d?.error?.message || msg; } catch {}
    throw new Error(msg);
  }
  if (!res.body) throw new Error("Streaming not supported");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let eventName = "message";
      let data = "";
      for (const line of chunk.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) data += (data ? "\n" : "") + line.slice(5).trim();
      }
      if (!data) continue;
      try { const parsed = JSON.parse(data) as SSEEvent; onEvent(eventName, parsed); } catch {}
    }
  }
}
export async function callBooking(sessionId: string, quoteId: string, cardLast4 = "4242") {
  return jfetch(`/api/v1/sessions/${sessionId}/bookings`, { method: "POST", body: JSON.stringify({ v: 1, quote_id: quoteId, traveler: { first_name: "Alex", last_name: "Kim", email: "alex@example.com", phone: "+14155550100" }, payment: { method: "mock_card", card_last4: cardLast4 }, idempotency_key: `b_${Date.now()}` }) });
}
export async function cancelBooking(sessionId: string, bookingId: string, categories?: string[]) {
  return jfetch(`/api/v1/sessions/${sessionId}/bookings/${bookingId}/cancel`, { method: "POST", body: JSON.stringify({ v: 1, categories, reason: "user_request" }) });
}
export type { Card, Message, TripContext };
