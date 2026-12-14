"""OTP generation, hashing and verification (open-source, no vendor lock-in)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from ...db import otp_codes, users, utcnow


def _hash_code(phone: str, code: str, pepper: str) -> str:
    material = f"{phone}:{code}".encode("utf-8")
    key = (pepper or "measulor-otp").encode("utf-8")
    return hmac.new(key, material, hashlib.sha256).hexdigest()


class OtpStore:
    def __init__(
        self,
        engine: Engine,
        *,
        pepper: str,
        code_length: int = 6,
        ttl_seconds: int = 300,
        max_attempts: int = 5,
        resend_cooldown_seconds: int = 45,
        max_per_hour: int = 8,
    ):
        self.engine = engine
        self.pepper = pepper
        self.code_length = max(4, min(8, code_length))
        self.ttl_seconds = ttl_seconds
        self.max_attempts = max_attempts
        self.resend_cooldown_seconds = resend_cooldown_seconds
        self.max_per_hour = max_per_hour

    def generate_code(self) -> str:
        upper = 10 ** self.code_length
        return str(secrets.randbelow(upper)).zfill(self.code_length)

    def can_send(self, phone: str) -> tuple[bool, str]:
        now = utcnow()
        hour_ago = now - timedelta(hours=1)
        with self.engine.connect() as conn:
            recent = conn.execute(
                select(otp_codes).where(otp_codes.c.phone == phone).order_by(otp_codes.c.created_at.desc())
            ).first()
            if recent and recent.created_at:
                created = recent.created_at
                if created.tzinfo is not None:
                    created = created.replace(tzinfo=None)
                elapsed = (now - created).total_seconds()
                if elapsed < self.resend_cooldown_seconds:
                    wait = int(self.resend_cooldown_seconds - elapsed) + 1
                    return False, f"Wait {wait}s before requesting another code"
            count = conn.execute(
                select(otp_codes.c.id).where(
                    otp_codes.c.phone == phone,
                    otp_codes.c.created_at >= hour_ago,
                )
            ).all()
            if len(count) >= self.max_per_hour:
                return False, "Too many OTP requests. Try again later."
        return True, ""

    def issue(self, phone: str, code: str) -> datetime:
        now = utcnow()
        expires = now + timedelta(seconds=self.ttl_seconds)
        digest = _hash_code(phone, code, self.pepper)
        with self.engine.begin() as conn:
            conn.execute(
                update(otp_codes)
                .where(otp_codes.c.phone == phone, otp_codes.c.consumed_at.is_(None))
                .values(consumed_at=now)
            )
            conn.execute(
                otp_codes.insert().values(
                    phone=phone,
                    code_hash=digest,
                    expires_at=expires,
                    attempts=0,
                    created_at=now,
                    consumed_at=None,
                )
            )
        return expires

    def verify(self, phone: str, code: str) -> tuple[bool, str]:
        code = (code or "").strip()
        if not code.isdigit() or len(code) != self.code_length:
            return False, "Enter the full code"
        digest = _hash_code(phone, code, self.pepper)
        now = utcnow()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(otp_codes)
                .where(otp_codes.c.phone == phone, otp_codes.c.consumed_at.is_(None))
                .order_by(otp_codes.c.created_at.desc())
            ).first()
            if not row:
                return False, "No active code. Request a new one."
            expires = row.expires_at
            if expires and getattr(expires, "tzinfo", None) is not None:
                expires = expires.replace(tzinfo=None)
            if expires and expires < now:
                conn.execute(update(otp_codes).where(otp_codes.c.id == row.id).values(consumed_at=now))
                return False, "Code expired. Request a new one."
            if row.attempts >= self.max_attempts:
                conn.execute(update(otp_codes).where(otp_codes.c.id == row.id).values(consumed_at=now))
                return False, "Too many attempts. Request a new code."
            if not hmac.compare_digest(row.code_hash, digest):
                conn.execute(
                    update(otp_codes).where(otp_codes.c.id == row.id).values(attempts=row.attempts + 1)
                )
                left = self.max_attempts - (row.attempts + 1)
                if left <= 0:
                    return False, "Too many attempts. Request a new code."
                return False, f"Wrong code. {left} attempt(s) left."
            conn.execute(update(otp_codes).where(otp_codes.c.id == row.id).values(consumed_at=now))
        return True, ""

    def upsert_user(self, phone: str, name: str = "") -> dict:
        now = utcnow()
        clean_name = (name or "").strip()[:120]
        with self.engine.begin() as conn:
            row = conn.execute(select(users).where(users.c.phone == phone)).first()
            if row:
                values = {"last_login_at": now}
                if clean_name and not row.name:
                    values["name"] = clean_name
                conn.execute(update(users).where(users.c.id == row.id).values(**values))
                user_id = row.id
                name_out = clean_name or row.name or ""
            else:
                result = conn.execute(
                    users.insert().values(
                        phone=phone,
                        name=clean_name,
                        created_at=now,
                        last_login_at=now,
                    )
                )
                user_id = result.inserted_primary_key[0]
                name_out = clean_name
        return {"id": int(user_id), "phone": phone, "name": name_out}

    def get_user(self, user_id: int) -> Optional[dict]:
        with self.engine.connect() as conn:
            row = conn.execute(select(users).where(users.c.id == int(user_id))).first()
        if not row:
            return None
        return {"id": int(row.id), "phone": row.phone, "name": row.name or ""}
