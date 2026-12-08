"""Public user accounts and saved conversations (ChatGPT-style history).

Mounted by main.py. main.py also injects the answering function with set_answer() so this module
doesn't import main (no circular import).
"""
import logging
import re
import sqlite3
from typing import Callable

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import config, db
from .mailer import send_verification
from .auth import (DUMMY_HASH, hash_password, make_token, read_token, throttle_check, throttle_clear,
                   throttle_record, verify_password)

log = logging.getLogger("accounts")
router = APIRouter(tags=["accounts"])

_answer: Callable | None = None
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def set_answer(fn: Callable) -> None:
    """fn(question: str, history: list[dict]) -> object with .model_dump() -> {answer, answerable, citations}"""
    global _answer
    _answer = fn


def current_user(authorization: str | None = Header(default=None)) -> dict:
    token = (authorization or "").removeprefix("Bearer ").strip()
    data = read_token(token) if token else None
    if not data or data.get("role") != "user":
        raise HTTPException(401, "Not logged in or session expired")
    user = db.user_by_id(int(data["sub"]))
    if not user:
        raise HTTPException(401, "Account no longer exists")
    if config.REQUIRE_EMAIL_VERIFICATION and not user["verified"]:
        raise HTTPException(403, "Please verify your email address first.")
    return user


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _session(user: dict) -> dict:
    return {
        "token": make_token(str(user["id"]), "user", config.USER_TOKEN_TTL),
        "user": {"id": user["id"], "email": user["email"], "name": user["name"]},
    }


# ---------- auth ----------
class RegisterRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="", max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


def _verify_link(user_id: int) -> str:
    token = make_token(str(user_id), "verify", 86400)
    return f"{config.PUBLIC_API_URL.rstrip('/')}/auth/verify?token={token}"


@router.post("/auth/register")
def register(req: RegisterRequest, request: Request, background: BackgroundTasks):
    if not config.ALLOW_REGISTRATION:
        raise HTTPException(403, "Registration is closed.")
    email = req.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Enter a valid email address")
    if config.ALLOWED_EMAIL_DOMAINS and email.rsplit("@", 1)[1] not in config.ALLOWED_EMAIL_DOMAINS:
        raise HTTPException(400, "Registration is limited to: " + ", ".join("@" + d for d in config.ALLOWED_EMAIL_DOMAINS))
    key = f"register:{_ip(request)}"
    throttle_check(key, 10, window=3600)  # 10 sign-ups per IP per hour
    throttle_record(key)
    try:
        uid = db.create_user(email, req.name.strip(), hash_password(req.password),
                             verified=not config.REQUIRE_EMAIL_VERIFICATION)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "An account with this email already exists")
    if config.REQUIRE_EMAIL_VERIFICATION:
        background.add_task(send_verification, email, _verify_link(uid))
        return {"verification_required": True, "email": email}
    return _session(db.user_by_id(uid))


@router.post("/auth/login")
def login(req: LoginRequest, request: Request):
    key = f"login:{_ip(request)}"
    throttle_check(key, 8)
    user = db.user_by_email(req.email.strip().lower())
    ok = verify_password(req.password, user["pw_hash"] if user else DUMMY_HASH)  # same work either way
    if not (user and ok):
        throttle_record(key)
        raise HTTPException(401, "Wrong email or password")
    throttle_clear(key)
    if config.REQUIRE_EMAIL_VERIFICATION and not user["verified"]:
        raise HTTPException(403, "Your email is not verified yet. Open the link we emailed you, or request a new one.")
    return _session(user)


class ResendRequest(BaseModel):
    email: str = Field(max_length=254)


@router.post("/auth/resend")
def resend(req: ResendRequest, request: Request, background: BackgroundTasks):
    email = req.email.strip().lower()
    for key, limit in ((f"resend-ip:{_ip(request)}", 5), (f"resend:{email}", 3)):  # per hour
        throttle_check(key, limit, window=3600)
        throttle_record(key)
    user = db.user_by_email(email)
    if user and not user["verified"]:
        background.add_task(send_verification, email, _verify_link(user["id"]))
    # same answer whether or not the account exists, so this can't be used to probe for emails
    return {"message": "If that account exists and is not verified yet, a new link was sent."}


def _page(title: str, text: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{title}</title><body style='font-family:system-ui,sans-serif;max-width:32rem;margin:4rem auto;"
        f"padding:0 1rem'><h2>{title}</h2><p>{text}</p></body>",
        status_code=status,
    )


@router.get("/auth/verify", response_class=HTMLResponse)
def verify(token: str):
    data = read_token(token)
    if not data or data.get("role") != "verify":
        return _page("Link invalid or expired", "Go back to the login page and choose “resend verification email”.", 400)
    db.set_verified(int(data["sub"]))
    return _page("Email verified ✅", "Your account is active. You can close this tab and log in.")


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return {"id": user["id"], "email": user["email"], "name": user["name"]}


# ---------- conversations ----------
class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)


class ConvChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


def _owned(user: dict, cid: str) -> dict:
    conv = db.get_conversation(user["id"], cid)
    if not conv:
        raise HTTPException(404, "Conversation not found")  # also hides other users' conversations
    return conv


@router.get("/conversations")
def list_conversations(user: dict = Depends(current_user)):
    return db.list_conversations(user["id"])


@router.post("/conversations")
def new_conversation(user: dict = Depends(current_user)):
    return db.create_conversation(user["id"])


@router.get("/conversations/{cid}")
def get_conversation(cid: str, user: dict = Depends(current_user)):
    conv = _owned(user, cid)
    return {**conv, "messages": db.get_messages(cid)}


@router.patch("/conversations/{cid}")
def rename_conversation(cid: str, req: RenameRequest, user: dict = Depends(current_user)):
    _owned(user, cid)
    db.rename_conversation(user["id"], cid, req.title.strip())
    return {"id": cid, "title": req.title.strip()}


@router.delete("/conversations/{cid}")
def delete_conversation(cid: str, user: dict = Depends(current_user)):
    _owned(user, cid)
    db.delete_conversation(user["id"], cid)
    return {"deleted": cid}


@router.post("/conversations/{cid}/chat")
def conversation_chat(cid: str, req: ConvChatRequest, user: dict = Depends(current_user)):
    conv = _owned(user, cid)
    history = [{"role": m["role"], "content": m["content"]} for m in db.get_messages(cid)]
    try:
        res = _answer(req.question, history).model_dump()
    except Exception:
        log.exception("conversation chat failed")
        raise HTTPException(500, "Something went wrong. Please try again.")  # nothing saved, so retry is clean
    db.add_exchange(cid, req.question, res["answer"], res["answerable"], res["citations"])
    title = conv["title"]
    if title == "New chat":
        title = " ".join(req.question.split())[:60]
        db.rename_conversation(user["id"], cid, title)
    return {**res, "title": title}