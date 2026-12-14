"""HTTP endpoints for phone OTP login."""

from __future__ import annotations

import logging

from flask import Blueprint, current_app, jsonify, request, session

from .phone import mask_phone, normalize_phone
from .sms import send_otp_sms

logger = logging.getLogger(__name__)
bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _ext():
    return current_app.extensions["measulor"]


def _otp_enabled() -> bool:
    return bool(_ext()["config"].otp_enabled)


@bp.get("/config")
def auth_config():
    config = _ext()["config"]
    user = None
    user_id = session.get("user_id")
    if user_id:
        profile = _ext()["otp"].get_user(int(user_id))
        if profile:
            user = {
                "id": profile["id"],
                "phone": mask_phone(profile["phone"]),
                "name": profile.get("name") or "",
            }
    return jsonify({
        "otp_enabled": config.otp_enabled,
        "code_length": config.otp_code_length,
        "ttl_seconds": config.otp_ttl_seconds,
        "default_region": config.otp_default_region,
        "user": user,
        "logged_in": user is not None,
    })


@bp.post("/request-otp")
def request_otp():
    if not _otp_enabled():
        return jsonify({"success": False, "message": "Phone login is not enabled"}), 503
    config = _ext()["config"]
    store = _ext()["otp"]
    body = request.get_json(silent=True) or {}
    phone = normalize_phone(body.get("phone") or "", config.otp_default_region)
    if not phone:
        return jsonify({"success": False, "message": "Enter a valid mobile number"}), 400
    ok, message = store.can_send(phone)
    if not ok:
        return jsonify({"success": False, "message": message}), 429
    code = store.generate_code()
    store.issue(phone, code)
    try:
        send_otp_sms(phone, code, config)
    except Exception:
        logger.exception("Failed to send OTP to %s", phone)
        return jsonify({"success": False, "message": "Could not send SMS. Try again shortly."}), 502
    payload = {
        "success": True,
        "message": f"Code sent to {mask_phone(phone)}",
        "phone_masked": mask_phone(phone),
        "expires_in": config.otp_ttl_seconds,
    }
    if not config.is_production and (config.otp_sms_provider or "auto") in ("", "auto", "console"):
        if not config.msg91_auth_key and not config.otp_sms_url:
            payload["dev_code"] = code
    return jsonify(payload)


@bp.post("/verify-otp")
def verify_otp():
    if not _otp_enabled():
        return jsonify({"success": False, "message": "Phone login is not enabled"}), 503
    config = _ext()["config"]
    store = _ext()["otp"]
    body = request.get_json(silent=True) or {}
    phone = normalize_phone(body.get("phone") or "", config.otp_default_region)
    code = str(body.get("code") or "").strip()
    name = str(body.get("name") or "").strip()
    if not phone:
        return jsonify({"success": False, "message": "Enter a valid mobile number"}), 400
    ok, message = store.verify(phone, code)
    if not ok:
        return jsonify({"success": False, "message": message}), 401
    profile = store.upsert_user(phone, name)
    session["user_id"] = profile["id"]
    session["user_phone"] = profile["phone"]
    session.permanent = True
    return jsonify({
        "success": True,
        "user": {
            "id": profile["id"],
            "phone": mask_phone(profile["phone"]),
            "name": profile.get("name") or "",
        },
    })


@bp.post("/logout")
def logout():
    session.pop("user_id", None)
    session.pop("user_phone", None)
    return jsonify({"success": True})


@bp.get("/me")
def me():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"success": True, "logged_in": False, "user": None})
    profile = _ext()["otp"].get_user(int(user_id))
    if not profile:
        session.pop("user_id", None)
        session.pop("user_phone", None)
        return jsonify({"success": True, "logged_in": False, "user": None})
    return jsonify({
        "success": True,
        "logged_in": True,
        "user": {
            "id": profile["id"],
            "phone": mask_phone(profile["phone"]),
            "name": profile.get("name") or "",
        },
    })
