"""SQLite storage for public users and their saved conversations (stdlib only)."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    pw_hash TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'New chat',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    answerable INTEGER,
    citations TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id, id);
"""

_ready = False


@contextmanager
def conn():
    global _ready
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    if not _ready:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
        if "verified" not in cols:  # database from before verification existed: those accounts count as verified
            c.execute("ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 1")
        _ready = True
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


# ---------- users ----------
def create_user(email: str, name: str, pw_hash: str, verified: bool) -> int:
    """Raises sqlite3.IntegrityError if the email already exists."""
    with conn() as c:
        cur = c.execute(
            "INSERT INTO users(email, name, pw_hash, verified, created_at) VALUES (?,?,?,?,?)",
            (email, name, pw_hash, int(verified), time.time()),
        )
        return cur.lastrowid


def set_verified(user_id: int) -> None:
    with conn() as c:
        c.execute("UPDATE users SET verified=1 WHERE id=?", (user_id,))


def user_by_email(email: str) -> dict | None:
    with conn() as c:
        row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        return dict(row) if row else None


def user_by_id(user_id: int) -> dict | None:
    with conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None


# ---------- conversations (every query is scoped to user_id) ----------
def create_conversation(user_id: int) -> dict:
    now = time.time()
    cid = uuid.uuid4().hex
    with conn() as c:
        c.execute(
            "INSERT INTO conversations(id, user_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
            (cid, user_id, "New chat", now, now),
        )
    return {"id": cid, "title": "New chat"}


def list_conversations(user_id: int) -> list[dict]:
    with conn() as c:
        rows = c.execute(
            "SELECT id, title, updated_at FROM conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 200",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_conversation(user_id: int, cid: str) -> dict | None:
    with conn() as c:
        row = c.execute(
            "SELECT id, title, updated_at FROM conversations WHERE id=? AND user_id=?", (cid, user_id)
        ).fetchone()
        return dict(row) if row else None


def rename_conversation(user_id: int, cid: str, title: str) -> bool:
    with conn() as c:
        cur = c.execute("UPDATE conversations SET title=? WHERE id=? AND user_id=?", (title, cid, user_id))
        return cur.rowcount > 0


def delete_conversation(user_id: int, cid: str) -> bool:
    with conn() as c:
        cur = c.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (cid, user_id))
        return cur.rowcount > 0


# ---------- messages (call only after get_conversation confirmed ownership) ----------
def get_messages(cid: str) -> list[dict]:
    with conn() as c:
        rows = c.execute(
            "SELECT role, content, answerable, citations FROM messages WHERE conversation_id=? ORDER BY id",
            (cid,),
        ).fetchall()
    return [
        {
            "role": r["role"],
            "content": r["content"],
            "answerable": None if r["answerable"] is None else bool(r["answerable"]),
            "citations": json.loads(r["citations"]),
        }
        for r in rows
    ]


def add_exchange(cid: str, question: str, answer: str, answerable: bool, citations: list[dict]) -> None:
    """Save the user question and the assistant reply together, and bump the conversation."""
    now = time.time()
    with conn() as c:
        c.execute(
            "INSERT INTO messages(conversation_id, role, content, created_at) VALUES (?,?,?,?)",
            (cid, "user", question, now),
        )
        c.execute(
            "INSERT INTO messages(conversation_id, role, content, answerable, citations, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (cid, "assistant", answer, int(answerable), json.dumps(citations), now),
        )
        c.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))