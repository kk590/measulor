"""HTTP endpoints for phone OTP login / logout / me."""

from flask import Blueprint, current_app, jsonify, request, session

bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _otp():
    return current_app.extensions["measulor"]["otp"]


def _store():
    return current_app.extensions["measulor"]["entitlements"]


@bp.post("/otp/request")
def request_otp():
    body = request.get_json(silent=True) or {}
    phone = body.get("phone") or body.get("mobile") or ""
    name = body.get("name") or ""
    ok, payload, status = _otp().request_otp(phone, name=name)
    return jsonify(payload), status


@bp.post("/otp/verify")
def verify_otp():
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
