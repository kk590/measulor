"""Verify Firebase Phone Auth ID tokens on the server (Render).

The browser completes real SMS OTP via Firebase. We only check the ID token
and map phone → local user / session. No SMS keys on the server.
"""

from __future__ import annotations

import logging
import os
import secrets
from typing import Optional, Tuple

from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from ...db import users, utcnow
from .otp import normalize_phone

logger = logging.getLogger(__name__)


def firebase_enabled() -> bool:
    return bool((os.environ.get("FIREBASE_PROJECT_ID") or "").strip())


def public_config() -> dict:
    """Values the browser needs to init Firebase (safe to expose)."""
    if not firebase_enabled():
        return {"enabled": False}
    return {
        "enabled": True,
        "apiKey": (os.environ.get("FIREBASE_API_KEY") or "").strip(),
        "authDomain": (os.environ.get("FIREBASE_AUTH_DOMAIN") or "").strip(),
        "projectId": (os.environ.get("FIREBASE_PROJECT_ID") or "").strip(),
        "appId": (os.environ.get("FIREBASE_APP_ID") or "").strip(),
        "messagingSenderId": (os.environ.get("FIREBASE_MESSAGING_SENDER_ID") or "").strip(),
    }


def verify_id_token(token: str) -> Tuple[bool, dict]:
    """Validate a Firebase ID token. Returns (ok, claims_or_error)."""
    project_id = (os.environ.get("FIREBASE_PROJECT_ID") or "").strip()
    if not project_id:
        return False, {"message": "Firebase is not configured on the server"}
    if not token or not isinstance(token, str) or len(token) < 20:
        return False, {"message": "Missing Firebase ID token"}
    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token
    except ImportError:
        logger.exception("google-auth is not installed")
        return False, {"message": "Server is missing google-auth"}
    try:
        claims = google_id_token.verify_firebase_token(
            token,
            google_requests.Request(),
            audience=project_id,
        )
    except Exception as exc:
        logger.warning("Firebase token verify failed: %s", exc)
        return False, {"message": "Invalid or expired sign-in token. Try again."}
    if not claims:
        return False, {"message": "Invalid sign-in token"}
    phone = claims.get("phone_number") or claims.get("phone")
    if not phone:
        return False, {"message": "This sign-in has no phone number"}
    phone = normalize_phone(phone) or phone
    return True, {
        "phone": phone,
        "uid": claims.get("sub") or claims.get("user_id") or "",
        "email": claims.get("email") or "",
        "name": claims.get("name") or "",
    }


class FirebaseAuthService:
    def __init__(self, engine: Engine):
        self.engine = engine

    def login_from_token(self, token: str, name: str = "") -> Tuple[bool, dict, int]:
        ok, payload = verify_id_token(token)
        if not ok:
            return False, payload, 401
        phone = payload["phone"]
        display = (name or payload.get("name") or "").strip()[:120]
        now = utcnow()
        with self.engine.begin() as conn:
            user = conn.execute(select(users).where(users.c.phone == phone)).first()
            if user:
                user_id = user.id
                updates = {"last_login_at": now}
                if display and not user.name:
                    updates["name"] = display
                conn.execute(update(users).where(users.c.id == user_id).values(**updates))
            else:
                user_id = secrets.token_hex(16)
                conn.execute(
                    users.insert().values(
                        id=user_id,
                        phone=phone,
                        name=display,
                        created_at=now,
                        last_login_at=now,
                    )
                )
        return True, {"success": True, "user_id": user_id, "phone": phone}, 200
