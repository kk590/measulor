"""Verify inter-service payment JSON from Lösung (HMAC-SHA256 + optional legacy secret)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any

REPLAY_WINDOW_SEC = 5 * 60
_USED_NONCES: dict[str, float] = {}


def _webhook_secret() -> str:
    return (os.environ.get("PAYMENT_WEBHOOK_SECRET") or os.environ.get("SAAS_ADMIN_SECRET") or "").strip()


def secure_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(str(a or ""), str(b or ""))


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _prune_nonces(now: float) -> None:
    dead = [k for k, exp in _USED_NONCES.items() if exp < now]
    for k in dead:
        _USED_NONCES.pop(k, None)
    if len(_USED_NONCES) > 20000:
        for k, _ in sorted(_USED_NONCES.items(), key=lambda kv: kv[1])[: len(_USED_NONCES) // 2]:
            _USED_NONCES.pop(k, None)


def verify_losung_message(body: dict | None) -> tuple[bool, dict, str]:
    """Return (ok, payload, error_message).

    Accepts:
    - Signed: message_id, timestamp, nonce, signature, payload (or flat fields)
    - Legacy: secret in body matching PAYMENT_WEBHOOK_SECRET
    """
    body = body or {}
    secret = _webhook_secret()
    if not secret:
        return False, {}, "Server webhook secret is not configured"

    signature = str(body.get("signature") or "").strip()
    message_id = str(body.get("message_id") or "").strip()
    nonce = str(body.get("nonce") or "").strip()
    timestamp = body.get("timestamp")

    if signature and message_id and nonce and timestamp is not None:
        payload = body.get("payload")
        if not isinstance(payload, dict):
            # Flat dual-format body from Lösung
            payload = {
                k: v
                for k, v in body.items()
                if k
                not in {
                    "secret",
                    "webhook_secret",
                    "message_id",
                    "timestamp",
                    "nonce",
                    "signature",
                    "payload",
                }
            }
        base = f"{message_id}.{timestamp}.{nonce}.{_canonical(payload)}"
        expected = hmac.new(secret.encode("utf-8"), base.encode("utf-8"), hashlib.sha256).hexdigest()
        if not secure_equal(expected, signature):
            return False, {}, "Invalid message signature"
        try:
            ts = int(timestamp)
        except (TypeError, ValueError):
            return False, {}, "Invalid timestamp"
        now = int(time.time())
        if abs(now - ts) > REPLAY_WINDOW_SEC:
            return False, {}, "Message timestamp out of window"
        _prune_nonces(time.time())
        key = f"{message_id}:{nonce}"
        if key in _USED_NONCES:
            return False, {}, "Replay detected"
        _USED_NONCES[key] = time.time() + REPLAY_WINDOW_SEC * 2
        return True, payload, ""

    got = str(body.get("secret") or body.get("webhook_secret") or "").strip()
    if not secure_equal(got, secret):
        return False, {}, "Unauthorized"

    payload = {
        k: v
        for k, v in body.items()
        if k not in {"secret", "webhook_secret", "message_id", "timestamp", "nonce", "signature", "payload"}
    }
    if isinstance(body.get("payload"), dict):
        payload = {**payload, **body["payload"]}
    return True, payload, ""
