"""Pluggable SMS delivery for OTP codes.

Open-source / self-host friendly:
  - console (default in non-production): log the code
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
    provider = (config.otp_sms_provider or "auto").strip().lower()
    if provider == "auto":
        if config.msg91_auth_key:
            provider = "msg91"
        elif config.otp_sms_url:
            provider = "webhook"
        else:
            provider = "console"
    if provider == "console":
        logger.warning("OTP for %s is %s (console provider — use only in dev/test)", phone, code)
        return
    if provider == "webhook":
        _send_webhook(phone, code, config)
        return
    if provider == "msg91":
        _send_msg91(phone, code, config)
        return
    raise RuntimeError(f"Unknown OTP SMS provider: {provider}")


def _send_webhook(phone: str, code: str, config: "Config") -> None:
    url = (config.otp_sms_url or "").strip()
    if not url:
        raise RuntimeError("OTP_SMS_URL is not set")
    body = json.dumps({
        "to": phone,
        "phone": phone,
        "code": code,
        "message": f"Your Measulor login code is {code}. Valid for {config.otp_ttl_seconds // 60} minutes.",
        "template": "measulor_otp",
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "Measulor-OTP/1.0"}
    if config.otp_sms_auth_header:
        headers["Authorization"] = config.otp_sms_auth_header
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
    key = (config.msg91_auth_key or "").strip()
    if not key:
        raise RuntimeError("MSG91_AUTH_KEY is not set")
    mobile = phone.lstrip("+")
    template_id = (config.msg91_template_id or "").strip()
    if template_id:
        url = "https://control.msg91.com/api/v5/flow/"
        payload = {"template_id": template_id, "recipients": [{"mobiles": mobile, "var1": code}]}
    else:
        url = "https://control.msg91.com/api/v5/otp"
        payload = {"mobile": mobile, "otp": code, "otp_length": len(code)}
        if template_id:
            payload["template_id"] = template_id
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
