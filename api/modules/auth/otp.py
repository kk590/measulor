"""Phone OTP: generate, store (hashed), verify. SMS is pluggable / optional.

Design goals (open-source friendly):
- No proprietary auth SaaS required for the OTP logic
- Codes stored as SHA-256 hashes, short TTL, attempt limits
- SMS via console (dev), HTTP webhook, or MSG91 when configured
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from sqlalchemy import select, update, delete
from sqlalchemy.engine import Engine

from ...db import otp_codes, users, utcnow

logger = logging.getLogger(__name__)

PHONE_RE = re.compile(r"^\+?[1-9]\d{7,14}$")
OTP_TTL_SECONDS = int(os.environ.get("OTP_TTL_SECONDS", "300"))
OTP_LENGTH = int(os.environ.get("OTP_LENGTH", "6"))
OTP_MAX_ATTEMPTS = int(os.environ.get("OTP_MAX_ATTEMPTS", "5"))
OTP_COOLDOWN_SECONDS = int(os.environ.get("OTP_COOLDOWN_SECONDS", "60"))


def normalize_phone(raw: str) -> Optional[str]:
    """Normalize to E.164-ish digits with optional leading +."""
    if not raw:
        return None
    s = re.sub(r"[\s\-().]", "", str(raw).strip())
    if s.startswith("00"):
        s = "+" + s[2:]
    # India local 10-digit → +91
    if re.fullmatch(r"[6-9]\d{9}", s):
        s = "+91" + s
    if s.startswith("+"):
        digits = s[1:]
        if digits.isdigit() and 8 <= len(digits) <= 15:
            return "+" + digits
        return None
    if s.isdigit() and 8 <= len(s) <= 15:
        return "+" + s
    return None


def _hash_code(code: str, phone: str, salt: str) -> str:
    material = f"{phone}:{code}:{salt}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


class OtpService:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.sms_provider = (os.environ.get("SMS_PROVIDER") or "console").strip().lower()
        self.sms_webhook_url = (os.environ.get("SMS_WEBHOOK_URL") or "").strip()
        self.msg91_auth_key = (os.environ.get("MSG91_AUTH_KEY") or "").strip()
        self.msg91_sender = (os.environ.get("MSG91_SENDER") or "MEASLR").strip()
        self.msg91_template_id = (os.environ.get("MSG91_TEMPLATE_ID") or "").strip()
        self.dev_return_code = (os.environ.get("OTP_DEV_RETURN_CODE") or "").strip().lower() in {
            "1", "true", "yes", "on",
        }

    def request_otp(self, phone_raw: str, name: str = "") -> Tuple[bool, dict, int]:
        phone = normalize_phone(phone_raw)
        if not phone:
            return False, {"message": "Enter a valid phone number with country code (e.g. +9198xxxxxxxx)"}, 400

        now = utcnow()
        with self.engine.begin() as conn:
            recent = conn.execute(
                select(otp_codes)
                .where(otp_codes.c.phone == phone)
                .order_by(otp_codes.c.created_at.desc())
                .limit(1)
            ).first()
            if recent and recent.created_at:
                created = recent.created_at
                if created.tzinfo is None:
                    created = created.replace(tzinfo=None)
                age = (now - created).total_seconds() if created else 9999
                if age < OTP_COOLDOWN_SECONDS:
                    wait = int(OTP_COOLDOWN_SECONDS - age)
                    return False, {"message": f"Wait {wait}s before requesting another code"}, 429

            conn.execute(delete(otp_codes).where(otp_codes.c.phone == phone))

            code = "".join(str(secrets.randbelow(10)) for _ in range(OTP_LENGTH))
            salt = secrets.token_hex(8)
            code_hash = _hash_code(code, phone, salt)
            expires = now + timedelta(seconds=OTP_TTL_SECONDS)
            conn.execute(
                otp_codes.insert().values(
                    phone=phone,
                    code_hash=code_hash,
                    salt=salt,
                    attempts=0,
                    expires_at=expires,
                    created_at=now,
                )
            )

        sent, send_err = self._send_sms(phone, code)
        payload = {
            "success": True,
            "phone": phone,
            "expires_in": OTP_TTL_SECONDS,
            "message": "OTP sent" if sent else (send_err or "OTP generated"),
        }
        if self.sms_provider == "console" or self.dev_return_code:
            payload["dev_code"] = code
            logger.info("OTP for %s: %s (expires in %ss)", phone, code, OTP_TTL_SECONDS)
        if not sent and self.sms_provider not in ("console", "none"):
            return False, {"message": send_err or "Could not send SMS"}, 502
        return True, payload, 200

    def verify_otp(self, phone_raw: str, code: str, name: str = "") -> Tuple[bool, dict, int]:
        phone = normalize_phone(phone_raw)
        code = re.sub(r"\s+", "", str(code or ""))
        if not phone or not code:
            return False, {"message": "Phone and OTP are required"}, 400

        now = utcnow()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(otp_codes)
                .where(otp_codes.c.phone == phone)
                .order_by(otp_codes.c.created_at.desc())
                .limit(1)
            ).first()
            if not row:
                return False, {"message": "No OTP requested for this number"}, 400
            if row.attempts >= OTP_MAX_ATTEMPTS:
                conn.execute(delete(otp_codes).where(otp_codes.c.phone == phone))
                return False, {"message": "Too many attempts. Request a new code"}, 429
            expires = row.expires_at
            if not expires or expires < now:
                conn.execute(delete(otp_codes).where(otp_codes.c.phone == phone))
                return False, {"message": "OTP expired. Request a new code"}, 400

            expected = _hash_code(code, phone, row.salt)
            if not secrets.compare_digest(expected, row.code_hash):
                conn.execute(
                    update(otp_codes)
                    .where(otp_codes.c.id == row.id)
                    .values(attempts=row.attempts + 1)
                )
                left = OTP_MAX_ATTEMPTS - (row.attempts + 1)
                return False, {"message": f"Wrong code. {max(0, left)} attempts left"}, 403

            conn.execute(delete(otp_codes).where(otp_codes.c.phone == phone))

            user = conn.execute(select(users).where(users.c.phone == phone)).first()
            if user:
                user_id = user.id
                if name and not user.name:
                    conn.execute(update(users).where(users.c.id == user_id).values(name=name.strip()[:120]))
                conn.execute(update(users).where(users.c.id == user_id).values(last_login_at=now))
            else:
                user_id = secrets.token_hex(16)
                conn.execute(
                    users.insert().values(
                        id=user_id,
                        phone=phone,
                        name=(name or "").strip()[:120],
                        created_at=now,
                        last_login_at=now,
                    )
                )

        return True, {"success": True, "user_id": user_id, "phone": phone}, 200

    def get_user(self, user_id: str) -> Optional[dict]:
        if not user_id:
            return None
        with self.engine.connect() as conn:
            row = conn.execute(select(users).where(users.c.id == user_id)).first()
        if not row:
            return None
        return {
            "id": row.id,
            "phone": row.phone,
            "name": row.name or "",
            "email": row.email or "",
        }

    def _send_sms(self, phone: str, code: str) -> Tuple[bool, str]:
        text = f"Measulor login code: {code}. Valid for {OTP_TTL_SECONDS // 60} min. Do not share."
        if self.sms_provider in ("console", "none", ""):
            logger.info("[SMS console] to=%s message=%s", phone, text)
            return True, ""

        if self.sms_provider == "webhook" and self.sms_webhook_url:
            try:
                data = urllib.parse.urlencode({"phone": phone, "message": text, "code": code}).encode()
                req = urllib.request.Request(self.sms_webhook_url, data=data, method="POST")
                with urllib.request.urlopen(req, timeout=10) as resp:
                    if 200 <= resp.status < 300:
                        return True, ""
                    return False, f"SMS webhook returned {resp.status}"
            except urllib.error.URLError as exc:
                logger.exception("SMS webhook failed")
                return False, str(exc.reason if hasattr(exc, "reason") else exc)

        if self.sms_provider == "msg91" and self.msg91_auth_key:
            try:
                import json
                payload = {
                    "template_id": self.msg91_template_id or "otp",
                    "recipients": [{"mobiles": phone.lstrip("+"), "OTP": code}],
                }
                body = json.dumps(payload).encode()
                req = urllib.request.Request(
                    "https://control.msg91.com/api/v5/flow/",
                    data=body,
                    method="POST",
                    headers={
                        "authkey": self.msg91_auth_key,
                        "Content-Type": "application/json",
                        "accept": "application/json",
                    },
                )
                with urllib.request.urlopen(req, timeout=12) as resp:
                    if 200 <= resp.status < 300:
                        return True, ""
                    return False, f"MSG91 returned {resp.status}"
            except Exception as exc:
                logger.exception("MSG91 send failed")
                return False, str(exc)

        logger.warning("Unknown SMS_PROVIDER=%s — logging OTP only", self.sms_provider)
        logger.info("[SMS fallback] to=%s code=%s", phone, code)
        return True, ""
