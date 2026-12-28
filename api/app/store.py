from __future__ import annotations
import json, uuid
from sqlmodel import select
from .db import SessionRecord, MessageRecord, ProfileRecord, db_session, utcnow
from .models.context import empty_context, new_id


def create_session(user_id=None, tz=None, locale="en-US"):
    sid = "s_" + uuid.uuid4().hex[:12]
    t = utcnow()
    ctx = empty_context(sid, user_id, tz)
    rec = SessionRecord(id=sid, user_id=user_id, client_timezone=tz, title="New trip",
                        context_json=json.dumps(ctx), created_at=t, updated_at=t)
    with db_session() as db:
        db.add(rec); db.commit()
    # greeting message
    greeting = "Hi! Where would you like to go?"
    add_message(sid, "assistant", greeting, suggestions=["Plan a weekend in Tokyo", "Road trip in Iceland", "Family beach holiday"])
    return sid, ctx, greeting


def get_session(session_id: str) -> SessionRecord | None:
    with db_session() as db:
        return db.get(SessionRecord, session_id)


def get_context(session_id: str) -> dict | None:
    rec = get_session(session_id)
    if not rec: return None
    return json.loads(rec.context_json)


def save_context(session_id: str, ctx: dict):
    with db_session() as db:
        rec = db.get(SessionRecord, session_id)
        if rec:
            rec.context_json = json.dumps(ctx)
            rec.updated_at = utcnow()
            db.add(rec); db.commit()


def update_title(session_id: str, title: str):
    with db_session() as db:
        rec = db.get(SessionRecord, session_id)
        if rec:
            rec.title = title; rec.updated_at = utcnow(); db.add(rec); db.commit()


def add_message(session_id: str, role: str, text: str, cards=None, suggestions=None, turn_id=None, message_id=None) -> str:
    mid = message_id or "m_" + uuid.uuid4().hex[:10]
    rec = MessageRecord(message_id=mid, session_id=session_id, turn_id=turn_id, role=role, text=text or "",
                        cards_json=json.dumps(cards or []), suggestions_json=json.dumps(suggestions or []), created_at=utcnow())
    with db_session() as db:
        db.add(rec); db.commit()
    return mid


def list_messages(session_id: str, limit: int = 50, before: str | None = None):
    with db_session() as db:
        msgs = db.exec(select(MessageRecord).where(MessageRecord.session_id == session_id)).all()
    msgs.sort(key=lambda m: m.created_at)
    if before:
        idx = next((i for i, m in enumerate(msgs) if m.message_id == before), len(msgs))
        msgs = msgs[:idx]
    msgs = msgs[-limit:]
    out = []
    for m in msgs:
        out.append({"message_id": m.message_id, "role": m.role, "text": m.text,
                    "cards": json.loads(m.cards_json or "[]"), "suggestions": json.loads(m.suggestions_json or "[]"),
                    "created_at": m.created_at})
    return out


def delete_session(session_id: str) -> bool:
    with db_session() as db:
        rec = db.get(SessionRecord, session_id)
        if not rec: return False
        msgs = db.exec(select(MessageRecord).where(MessageRecord.session_id == session_id)).all()
        for m in msgs: db.delete(m)
        db.delete(rec); db.commit()
    return True


def get_profile(user_id: str) -> dict:
    with db_session() as db:
        rec = db.get(ProfileRecord, user_id)
        if not rec:
            return {"user_id": user_id, "preferences": {}, "updated_at": utcnow()}
        return {"user_id": user_id, "preferences": json.loads(rec.preferences_json or "{}"), "updated_at": rec.updated_at}


def put_profile(user_id: str, preferences: dict) -> dict:
    t = utcnow()
    with db_session() as db:
        rec = db.get(ProfileRecord, user_id)
        if rec:
            rec.preferences_json = json.dumps(preferences); rec.updated_at = t
        else:
            rec = ProfileRecord(user_id=user_id, preferences_json=json.dumps(preferences), updated_at=t)
        db.add(rec); db.commit()
    return {"user_id": user_id, "preferences": preferences, "updated_at": t}
