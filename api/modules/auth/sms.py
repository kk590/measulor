"""Pluggable SMS delivery for OTP codes.

Open-source / self-host friendly:
  - console (default in non-production): log the code
  - shared / sms_gateway: shared multi-product gateway (textbee backend)
  - webhook: POST JSON to OTP_SMS_URL
  - msg91: India HTTP API when MSG91_AUTH_KEY is set

No proprietary SDK required.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ...config import Config

logger = logging.getLogger(__name__)


def send_otp_sms(phone: str, code: str, config: "Config") -> None:
    provider = (getattr(config, "otp_sms_provider", None) or "auto")
    if isinstance(provider, str):
        provider = provider.strip().lower()
    else:
        provider = "auto"

    if provider == "auto":
        if getattr(config, "msg91_auth_key", None):
            provider = "msg91"
        elif getattr(config, "otp_sms_url", None):
            provider = "webhook"
        else:
            provider = "console"

    if provider == "console":
        logger.warning("OTP for %s is %s (console provider — use only in dev/test)", phone, code)
        return
    if provider in ("shared", "sms_gateway", "gateway"):
        _send_shared_gateway(phone, code, config)
        return
    if provider == "webhook":
        _send_webhook(phone, code, config)
        return
    if provider == "msg91":
        _send_msg91(phone, code, config)
        return
    raise RuntimeError(f"Unknown OTP SMS provider: {provider}")


def _send_shared_gateway(phone: str, code: str, config: "Config") -> None:
    import os

    base = (os.environ.get("SMS_GATEWAY_URL") or "").strip().rstrip("/")
    api_key = (os.environ.get("SMS_GATEWAY_API_KEY") or "").strip()
    if not base:
        raise RuntimeError("SMS_GATEWAY_URL is not set")
    if not api_key:
        raise RuntimeError("SMS_GATEWAY_API_KEY is not set")

    ttl_min = max(1, int(getattr(config, "otp_ttl_seconds", 300)) // 60)
    message = f"Your Measulor login code is {code}. Valid for {ttl_min} minutes."
    url = f"{base}/v1/sms/send"
    body = json.dumps({
        "to": phone,
        "message": message,
        "reference": f"measulor-otp-{phone[-4:]}",
    }).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-API-Key": api_key,
        "User-Agent": "Measulor-OTP/1.0",
    }
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 400:
                raise RuntimeError(f"SMS gateway HTTP {resp.status}: {raw[:200]}")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                return
            if data.get("success") is False:
                raise RuntimeError(data.get("error") or "SMS gateway rejected the message")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"SMS gateway failed: HTTP {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"SMS gateway unreachable: {exc.reason}") from exc


def _send_webhook(phone: str, code: str, config: "Config") -> None:
    url = (getattr(config, "otp_sms_url", None) or "").strip()
    if not url:
        raise RuntimeError("OTP_SMS_URL is not set")
    body = json.dumps({
        "to": phone,
        "phone": phone,
        "code": code,
        "message": f"Your Measulor login code is {code}. Valid for {getattr(config, 'otp_ttl_seconds', 300) // 60} minutes.",
        "template": "measulor_otp",
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "Measulor-OTP/1.0"}
    auth_header = getattr(config, "otp_sms_auth_header", None)
    if auth_header:
        headers["Authorization"] = auth_header
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"SMS webhook returned HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"SMS webhook failed: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"SMS webhook unreachable: {exc.reason}") from exc


def _send_msg91(phone: str, code: str, config: "Config") -> None:
    key = (getattr(config, "msg91_auth_key", None) or "").strip()
    if not key:
        raise RuntimeError("MSG91_AUTH_KEY is not set")
    mobile = phone.lstrip("+")
    template_id = (getattr(config, "msg91_template_id", None) or "").strip()
    if template_id:
        url = "https://control.msg91.com/api/v5/flow/"
        payload = {"template_id": template_id, "recipients": [{"mobiles": mobile, "var1": code}]}
    else:
        url = "https://control.msg91.com/api/v5/otp"
        payload = {"mobile": mobile, "otp": code, "otp_length": len(code)}
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "authkey": key, "User-Agent": "Measulor-OTP/1.0"}
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 400:
                raise RuntimeError(f"MSG91 HTTP {resp.status}: {raw[:200]}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"MSG91 failed: HTTP {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"MSG91 unreachable: {exc.reason}") from exc
