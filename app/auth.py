"""Shared auth helpers for admin and public users (stdlib only).

Tokens are HMAC-signed, expire, and carry a role ("admin" or "user"), so a user token can never act as admin.
Passwords are stored as  scrypt:<salt hex>:<hash hex>.
"""
import base64
import hashlib
import hmac
import json
import os
import time

from fastapi import HTTPException

from . import config


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _sign(body: str) -> str:
    if not config.AUTH_SECRET:
        raise HTTPException(503, "Auth is not configured (set ADMIN_SECRET or AUTH_SECRET in .env).")
    return _b64(hmac.new(config.AUTH_SECRET.encode(), body.encode(), hashlib.sha256).digest())


def make_token(sub: str, role: str, ttl: int) -> str:
    body = _b64(json.dumps({"sub": sub, "role": role, "exp": int(time.time()) + ttl}).encode())
    return f"{body}.{_sign(body)}"


def read_token(token: str) -> dict | None:
    try:
        body, sig = token.split(".")
        if not hmac.compare_digest(sig, _sign(body)):
            return None
        data = json.loads(_unb64(body))
        return data if data["exp"] > time.time() else None
    except HTTPException:
        raise
    except Exception:
        return None


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt:{salt.hex()}:{h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, hash_hex = stored.split(":")
        h = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(h.hex(), hash_hex)
    except Exception:
        return False


DUMMY_HASH = hash_password("not-a-real-password")  # verified against for unknown users (same timing)

# ---- in-memory brute-force brake (per process; resets on restart) ----
_hits: dict[str, list[float]] = {}


def throttle_check(key: str, limit: int, window: int = 300) -> None:
    now = time.time()
    recent = [t for t in _hits.get(key, []) if now - t < window]
    _hits[key] = recent
    if len(recent) >= limit:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")


def throttle_record(key: str) -> None:
    _hits.setdefault(key, []).append(time.time())


def throttle_clear(key: str) -> None:
    _hits.pop(key, None)
