"""HTTP endpoints for phone login (Firebase or legacy OTP) / logout / me."""

from flask import Blueprint, current_app, jsonify, request, session

from . import firebase_auth

bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _otp():
    return current_app.extensions["measulor"]["otp"]


def _firebase():
    return current_app.extensions["measulor"].get("firebase")


def _store():
    return current_app.extensions["measulor"]["entitlements"]


@bp.get("/config")
def auth_config():
    """Public Firebase web config when FIREBASE_PROJECT_ID is set."""
    cfg = firebase_auth.public_config()
    return jsonify({"success": True, "firebase": cfg, "legacy_otp": not cfg.get("enabled")})


@bp.post("/firebase")
def firebase_login():
    """Browser finished Firebase Phone Auth; verify ID token and open session."""
    body = request.get_json(silent=True) or {}
    token = body.get("id_token") or body.get("idToken") or body.get("token") or ""
    name = body.get("name") or ""
    service = _firebase()
    if service is None:
        return jsonify({"success": False, "message": "Firebase auth is not enabled on this server"}), 503
    ok, payload, status = service.login_from_token(token, name=name)
    if not ok:
        return jsonify(payload), status
    user_id = payload["user_id"]
    session["user_id"] = user_id
    session["phone"] = payload["phone"]
    session.permanent = True
    entitlement = _store().summary_for_user(user_id, session.get("customer_id"))
    return jsonify({
        "success": True,
        "user": _otp().get_user(user_id),
        "entitlement": entitlement,
    })


@bp.post("/otp/request")
def request_otp():
    if firebase_auth.firebase_enabled():
        return jsonify({
            "success": False,
            "message": "Use Firebase Phone Auth in the browser (real SMS). This endpoint is disabled.",
            "firebase": True,
        }), 400
    body = request.get_json(silent=True) or {}
    phone = body.get("phone") or body.get("mobile") or ""
    name = body.get("name") or ""
    ok, payload, status = _otp().request_otp(phone, name=name)
    return jsonify(payload), status


@bp.post("/otp/verify")
def verify_otp():
    if firebase_auth.firebase_enabled():
        return jsonify({
            "success": False,
            "message": "Use Firebase Phone Auth in the browser.",
            "firebase": True,
        }), 400
    body = request.get_json(silent=True) or {}
    phone = body.get("phone") or body.get("mobile") or ""
    code = body.get("code") or body.get("otp") or ""
    name = body.get("name") or ""
    ok, payload, status = _otp().verify_otp(phone, code, name=name)
    if not ok:
        return jsonify(payload), status
    user_id = payload["user_id"]
    session["user_id"] = user_id
    session["phone"] = payload["phone"]
    session.permanent = True
    entitlement = _store().summary_for_user(user_id, session.get("customer_id"))
    return jsonify({
        "success": True,
        "user": _otp().get_user(user_id),
        "entitlement": entitlement,
    })


@bp.get("/me")
def me():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"success": True, "authenticated": False, "user": None,
                        "entitlement": _store().summary_for_user(None, session.get("customer_id"))})
    user = _otp().get_user(user_id)
    if not user:
        session.pop("user_id", None)
        return jsonify({"success": True, "authenticated": False, "user": None,
                        "entitlement": _store().summary(session.get("customer_id"))})
    return jsonify({
        "success": True,
        "authenticated": True,
        "user": user,
        "entitlement": _store().summary_for_user(user_id, session.get("customer_id")),
    })


@bp.post("/logout")
def logout():
    session.pop("user_id", None)
    session.pop("phone", None)
    if (request.get_json(silent=True) or {}).get("unlink_billing"):
        session.pop("customer_id", None)
        session.pop("customer_email", None)
    return jsonify({"success": True})
