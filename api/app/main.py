from __future__ import annotations
import asyncio, json
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, Response
from sqlalchemy import text
from .config import get_settings
from . import store
from .orchestrator import (chat_turn, quote_booking, create_booking, cancel_booking, select_option,
                           _normalize_slot_value)
from .db import db_session, utcnow, get_engine
from .models.context import (ALLOWED_PATHS, get_slot, set_slot, del_slot, bump_revision, make_slot)
from .policy import derive, invalidate

app = FastAPI(title="AI Travel Concierge Demo", version=get_settings().app_version)
s = get_settings()
app.add_middleware(CORSMiddleware, allow_origins=s.cors_origin_list or ["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])


def err(status: int, code: str, message: str, details=None, retryable: bool = False):
    return JSONResponse(status_code=status, content={"v": 1, "error": {"code": code, "message": message,
                                                                      "details": details, "retryable": retryable}})


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    return err(500, "internal", "Something went wrong.")


@app.get("/api/v1/health")
def health():
    try:
        with db_session() as db:
            db.exec(text("SELECT 1"))
        db_ok = "ok"
    except Exception:
        db_ok = "error"
    st = get_settings()
    return {"v": 1, "status": "ok", "version": st.app_version, "expedia_mode": st.effective_expedia_mode,
            "llm_mode": st.effective_llm_mode, "db": db_ok, "time": utcnow()}


@app.post("/api/v1/sessions", status_code=201)
async def create_session(request: Request):
    body = await _json(request)
    sid, ctx, greeting = store.create_session(body.get("user_id"), body.get("client_timezone"), body.get("locale", "en-US"))
    msgs = store.list_messages(sid)
    g = msgs[0] if msgs else {"message_id": "m_1", "role": "assistant", "text": greeting}
    return {"v": 1, "session_id": sid, "created_at": ctx["created_at"], "trip_context": ctx,
            "greeting": {"message_id": g["message_id"], "role": "assistant", "text": g["text"],
                         "suggestions": g.get("suggestions") or ["Plan a weekend in Tokyo", "Road trip in Iceland", "Family beach holiday"]}}


@app.get("/api/v1/sessions/{session_id}")
def get_session(session_id: str):
    rec = store.get_session(session_id)
    if not rec:
        return err(404, "session_not_found", "Session not found")
    msgs = store.list_messages(session_id, limit=1000)
    return {"v": 1, "session_id": rec.id, "created_at": rec.created_at, "updated_at": rec.updated_at,
            "title": rec.title, "message_count": len(msgs)}


@app.get("/api/v1/sessions/{session_id}/messages")
def get_messages(session_id: str, limit: int = 50, before: str | None = None):
    if not store.get_session(session_id):
        return err(404, "session_not_found", "Session not found")
    msgs = store.list_messages(session_id, limit=limit, before=before)
    return {"v": 1, "messages": msgs, "has_more": False}


@app.delete("/api/v1/sessions/{session_id}")
def delete_session(session_id: str):
    if not store.delete_session(session_id):
        return err(404, "session_not_found", "Session not found")
    return Response(status_code=204)


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


@app.post("/api/v1/chat/stream")
async def chat_stream(request: Request):
    body = await _json(request)
    session_id = body.get("session_id")
    if not session_id or not store.get_session(session_id):
        return err(404, "session_not_found", "Session not found")
    message = body.get("message") or ""
    action = body.get("action")
    if not message and not action:
        return err(422, "validation_error", "message or action is required")
    async def gen():
        result = None
        task = asyncio.create_task(asyncio.to_thread(chat_turn, session_id, message, action))
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=2.0)
                if done:
                    break
                yield ": ping\n\n"
            result = task.result()
        except Exception:  # noqa: BLE001
            tid = "t_pending"
            result = {"events": [
                {"v": 1, "turn_id": tid, "seq": 0, "type": "error", "code": "internal", "message": "Something went wrong.", "retryable": True},
                {"v": 1, "turn_id": tid, "seq": 1, "type": "done", "context_revision": 0, "finish_reason": "error"}],
                "context_revision": 0}
        turn_id = result.get("turn_id", "t_pending")
        for ev in result["events"]:
            seq = ev.get("seq", 0)
            payload = json.dumps(ev, ensure_ascii=False)
            yield f"id: {turn_id}:{seq}\nevent: {ev['type']}\ndata: {payload}\n\n"
            await asyncio.sleep(0.01)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/v1/sessions/{session_id}/context")
def get_context(session_id: str):
    ctx = store.get_context(session_id)
    if ctx is None:
        return err(404, "session_not_found", "Session not found")
    return {"v": 1, "trip_context": ctx}


@app.patch("/api/v1/sessions/{session_id}/context")
async def patch_context(session_id: str, request: Request):
    ctx = store.get_context(session_id)
    if ctx is None:
        return err(404, "session_not_found", "Session not found")
    body = await _json(request)
    base = body.get("base_revision")
    if base is None:
        hdr = request.headers.get("If-Match")
        if hdr:
            try: base = int(hdr.strip('"'))
            except Exception: base = None
    if base is None:
        return err(422, "validation_error", "base_revision is required")
    if int(base) != int(ctx.get("revision", 0)):
        return err(409, "revision_conflict", "Trip context changed", details=ctx)
    imported = __import__("copy").deepcopy(ctx)
    changes = []
    for op in body.get("ops") or []:
        path = op.get("path")
        if path not in ALLOWED_PATHS:
            return err(422, "validation_error", f"Unknown slot path: {path}")
        old = get_slot(ctx, path)
        old_val = old.get("value") if old else None
        typ = op.get("op")
        if typ == "set":
            val = _normalize_slot_value(path, op.get("value"))
            set_slot(ctx, path, make_slot(val, "user_stated", "ui", confirmed=True))
        elif typ == "confirm":
            if old:
                old["confirmed"] = True
        elif typ == "clear":
            del_slot(ctx, path)
        else:
            return err(422, "validation_error", f"Unknown op: {typ}")
        new = get_slot(ctx, path)
        new_val = new.get("value") if new else None
        changes.append({"path": path, "old": old_val, "new": new_val})
    derive(ctx)
    # compute all changed paths for invalidation
    changed_paths = []
    for sec in ["shared", "flight", "hotel", "transfer", "car_rental", "activities", "itinerary"]:
        a, b = imported.get(sec, {}), ctx.get(sec, {})
        for k in set(a) | set(b):
            if (a.get(k) or {}).get("value") != (b.get(k) or {}).get("value") or (a.get(k) or {}).get("provenance") != (b.get(k) or {}).get("provenance"):
                changed_paths.append(f"{sec}.{k}")
    bump_revision(ctx)
    invalidated = invalidate(ctx, changed_paths, f"slot changed: {', '.join(changed_paths[:3])}") if changed_paths else []
    store.save_context(session_id, ctx)
    prompt = None
    if invalidated:
        prompt = "Your trip details changed. Refresh " + " and ".join(invalidated) + "?"
    return {"v": 1, "trip_context": ctx, "changes": changes, "invalidated": invalidated, "follow_up_prompt": prompt}


@app.post("/api/v1/sessions/{session_id}/selections")
async def post_selection(session_id: str, request: Request):
    ctx = store.get_context(session_id)
    if ctx is None:
        return err(404, "session_not_found", "Session not found")
    body = await _json(request)
    base = body.get("base_revision", ctx.get("revision", 0))
    if int(base) != int(ctx.get("revision", 0)):
        return err(409, "revision_conflict", "Trip context changed", details=ctx)
    cat, oid = body.get("category"), body.get("option_id")
    old = __import__("copy").deepcopy(ctx)
    try:
        sel = select_option(ctx, session_id, cat, oid)
    except ValueError:
        return err(409, "selection_invalid", "That option is not available in the latest results.")
    derive(ctx)
    bump_revision(ctx)
    changes = []
    for sec in ["shared", "flight", "hotel", "transfer", "car_rental", "activities", "itinerary"]:
        a, b = old.get(sec, {}), ctx.get(sec, {})
        for k in set(a) | set(b):
            if (a.get(k) or {}).get("value") != (b.get(k) or {}).get("value") or (a.get(k) or {}).get("provenance") != (b.get(k) or {}).get("provenance"):
                changes.append({"path": f"{sec}.{k}", "old": (a.get(k) or {}).get("value"), "new": (b.get(k) or {}).get("value")})
    store.save_context(session_id, ctx)
    return {"v": 1, "trip_context": ctx, "changes": changes, "invalidated": []}


@app.post("/api/v1/sessions/{session_id}/bookings/quote")
async def bookings_quote(session_id: str, request: Request):
    ctx = store.get_context(session_id)
    if ctx is None:
        return err(404, "session_not_found", "Session not found")
    body = await _json(request)
    try:
        q = quote_booking(ctx, session_id, body.get("categories"))
    except ValueError:
        return err(409, "selection_invalid", "Select at least one option before requesting a quote.")
    store.save_context(session_id, ctx)
    return {"v": 1, **q}


@app.post("/api/v1/sessions/{session_id}/bookings", status_code=201)
async def bookings_create(session_id: str, request: Request):
    ctx = store.get_context(session_id)
    if ctx is None:
        return err(404, "session_not_found", "Session not found")
    body = await _json(request)
    quote_id = body.get("quote_id")
    payment = body.get("payment") or {}
    try:
        b = create_booking(ctx, session_id, quote_id, str(payment.get("card_last4") or "4242"), body.get("idempotency_key"))
    except KeyError as e:
        if "quote" in str(e): return err(404, "quote_not_found", "Quote not found")
        return err(404, "booking_not_found", "Booking not found")
    except ValueError as e:
        if str(e) == "payment_declined":
            return err(402, "payment_declined", "Your demo card was declined.", retryable=True)
        if str(e) == "quote_expired":
            return err(409, "quote_expired", "This quote has expired. Request a new quote.")
        return err(422, "validation_error", str(e))
    store.save_context(session_id, ctx)
    return {"v": 1, "booking_id": b["booking_id"], "status": b["status"],
            "confirmation_code": b["confirmation_code"], "items": b["items"], "total": b["total"],
            "is_simulated": True, "card": b["card"]}


@app.get("/api/v1/sessions/{session_id}/bookings")
def get_bookings(session_id: str):
    ctx = store.get_context(session_id)
    if ctx is None:
        return err(404, "session_not_found", "Session not found")
    return {"v": 1, "bookings": ctx.get("bookings", [])}


@app.post("/api/v1/sessions/{session_id}/bookings/{booking_id}/cancel")
async def cancel_booking_endpoint(session_id: str, booking_id: str, request: Request):
    ctx = store.get_context(session_id)
    if ctx is None:
        return err(404, "session_not_found", "Session not found")
    body = await _json(request)
    try:
        b = cancel_booking(ctx, session_id, booking_id, body.get("categories"))
    except KeyError:
        return err(404, "booking_not_found", "Booking not found")
    except ValueError:
        return err(404, "booking_not_found", "Booking not found")
    store.save_context(session_id, ctx)
    return {"v": 1, **b}


@app.get("/api/v1/profiles/{user_id}")
def get_profile(user_id: str):
    return {"v": 1, **store.get_profile(user_id)}


@app.put("/api/v1/profiles/{user_id}")
async def put_profile(user_id: str, request: Request):
    body = await _json(request)
    return {"v": 1, **store.put_profile(user_id, body.get("preferences") or {})}


def reset_for_tests():
    from .db import set_database_url, _engine
    return None
