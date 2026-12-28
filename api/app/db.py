from __future__ import annotations
import json, os
from datetime import datetime, timezone
from sqlmodel import SQLModel, Field, create_engine, Session, select


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class SessionRecord(SQLModel, table=True):
    __tablename__ = "sessions"
    id: str = Field(primary_key=True)
    user_id: str | None = None
    client_timezone: str | None = None
    title: str = "New trip"
    context_json: str = "{}"
    created_at: str
    updated_at: str


class MessageRecord(SQLModel, table=True):
    __tablename__ = "messages"
    message_id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    turn_id: str | None = None
    role: str
    text: str = ""
    cards_json: str = "[]"
    suggestions_json: str = "[]"
    created_at: str


class ProfileRecord(SQLModel, table=True):
    __tablename__ = "profiles"
    user_id: str = Field(primary_key=True)
    preferences_json: str = "{}"
    updated_at: str


_engine = None


def set_database_url(url: str):
    global _engine
    if url.startswith("sqlite:///") and url != "sqlite:///:memory:":
        path = url[len("sqlite:///"):]
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
    _engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    SQLModel.metadata.create_all(_engine)
    return _engine


def get_engine():
    global _engine
    if _engine is None:
        from .config import get_settings
        set_database_url(get_settings().database_url)
    return _engine


def db_session() -> Session:
    return Session(get_engine())
