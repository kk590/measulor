"""HTTP endpoints for Paddle checkout, purchase claiming, customer portal, webhooks, and UPI unlock."""

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, jsonify, make_response, request, session

from ...pricing_tiers import all_price_ids, load_tiers
from .paddle import PaddleError, verify_signature
from .webhook_security import verify_losung_message

logger = logging.getLogger(__name__)
bp = Blueprint("payments", __name__, url_prefix="/api/payments")

TRANSACTION_ID = re.compile(r"^txn_[a-z0-9]{26}$")
CLAIM_WITHOUT_EMAIL = timedelta(hours=2)


def _secure_json(payload, status: int = 200):
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _is_recent(transaction: dict) -> bool:
    stamp = transaction.get("billed_at") or transaction.get("created_at")
    if not stamp:
        return False
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    return datetime.now(timezone.utc) - when <= CLAIM_WITHOUT_EMAIL


def _services():
    ext = current_app.extensions["measulor"]
    return ext["config"], ext["entitlements"], ext["paddle"]


def _request_country() -> str | None:
    for header in (
        "CF-IPCountry",
        "X-Vercel-IP-Country",
        "X-Country-Code",
        "CloudFront-Viewer-Country",
    ):
        raw = (request.headers.get(header) or "").strip().upper()
        if not raw or raw in {"XX", "T1", "OTHERS", "UNKNOWN", "ZZ"}:
            continue
        if len(raw) == 2 and raw.isalpha():
            return raw
    return None


def _entitlement_payload(store):
    return store.summary_for_user(
        session.get("user_id"),
        session.get("customer_id"),
        session.get("phone"),
    )


@bp.get("/config")
def payment_config():
    config, store, _ = _services()
    return _secure_json({
        "required": config.require_payment,
        "environment": config.paddle_environment or None,
        "client_token": config.paddle_client_token or None,
        "price_id": config.paddle_price_id or None,
        "checkout_url": config.paddle_checkout_url or None,
        "price_label": config.price_label,
        "entitlement": _entitlement_payload(store),
        "customer_email": session.get("customer_email") or None,
        "authenticated": bool(session.get("user_id")),
        "phone": session.get("phone") or None,
        "country": _request_country(),
    })


@bp.get("/pricing")
def pricing_config():
    config, _, _ = _services()
    if not config.paddle_environment:
        return _secure_json({
            "success": False,
            "message": "PADDLE_ENVIRONMENT is not set (must be sandbox or production)",
        }, 503)
    if not config.paddle_client_token:
        return _secure_json({
            "success": False,
            "message": "PADDLE_CLIENT_TOKEN is not set",
        }, 503)
    tiers = [t.to_public() for t in load_tiers()]
    return _secure_json({
        "success": True,
        "environment": config.paddle_environment,
        "client_token": config.paddle_client_token,
        "country": _request_country(),
        "customer_email": session.get("customer_email") or None,
        "success_path": "/welcome",
        "tiers": tiers,
        "price_ids": all_price_ids(),
    })


@bp.post("/claim")
def claim_transaction():
    config, store, paddle = _services()
    if paddle is None:
        return _secure_json({"success": False, "message": "Payments are not configured"}, 503)
    body = request.get_json(silent=True) or {}
    transaction_id = str(body.get("transaction_id", "")).strip()
    email = str(body.get("email", "")).strip().lower()
    if not TRANSACTION_ID.match(transaction_id):
        return _secure_json({"success": False, "message": "Invalid transaction ID"}, 400)
    try:
        transaction = paddle.get_transaction(transaction_id)
    except PaddleError as exc:
        logger.warning("Claim of %s failed: %s", transaction_id, exc)
        return _secure_json({"success": False, "message": "Transaction not found"}, 404)

    if transaction.get("status") not in ("paid", "completed") or store.awaiting_subscription(transaction):
        return _secure_json({"success": False, "pending": True,
                            "message": "Payment is still processing. Try again in a few seconds."}, 409)
    if not store.transaction_has_price(transaction):
        return _secure_json({"success": False, "message": "Transaction does not include this product"}, 400)
    if not _is_recent(transaction):
        if not email:
            return _secure_json({"success": False, "email_required": True,
                                "message": "Enter the email address used at checkout to restore this purchase"}, 403)
        try:
            customer = paddle.get_customer(transaction.get("customer_id", ""))
        except PaddleError as exc:
            logger.warning("Customer lookup for %s failed: %s", transaction_id, exc)
            return _secure_json({"success": False, "message": "Could not verify this purchase"}, 502)
        if (customer.get("email") or "").strip().lower() != email:
            return _secure_json({"success": False, "email_required": True,
                                "message": "That email doesn't match this purchase"}, 403)
    customer_id = store.record_transaction(transaction)
    if not customer_id:
        return _secure_json({"success": False, "message": "Transaction does not include this product"}, 400)
    session["customer_id"] = customer_id
    session.permanent = True
    if email:
        session["customer_email"] = email
    return _secure_json({"success": True, "entitlement": _entitlement_payload(store)})


@bp.post("/portal")
def customer_portal():
    _, store, paddle = _services()
    customer_id = session.get("customer_id")
    if paddle is None or not customer_id:
        return _secure_json({"success": False, "message": "No purchase linked to this browser"}, 400)
    try:
        portal = paddle.create_portal_session(customer_id, store.active_subscription_ids(customer_id))
    except PaddleError as exc:
        logger.error("Portal session failed: %s", exc)
        return _secure_json({"success": False, "message": "Could not open billing portal"}, 502)
    return _secure_json({"success": True, "url": portal.get("urls", {}).get("general", {}).get("overview")})


@bp.post("/logout")
def unlink():
    session.pop("customer_id", None)
    session.pop("customer_email", None)
    return _secure_json({"success": True})


@bp.patch("")
@bp.patch("/")
def upi_unlock():
    """Called by Lösung after Mark paid / Cancel.

    Accepts legacy { txn_id, status, secret, ... } or signed HMAC envelope
    (message_id, timestamp, nonce, signature, payload).
    Permissions always come from server-side grant_access — never from body.role.
    """
    _, store, _ = _services()
    body = request.get_json(silent=True) or {}

    ok, payload, err = verify_losung_message(body)
    if not ok:
        return _secure_json({"ok": False, "message": err or "Unauthorized"}, 401)

    # Never trust privilege flags from the client
    for banned in ("role", "admin", "premium", "is_admin", "user_id"):
        payload.pop(banned, None)

    txn_id = str(payload.get("txn_id") or payload.get("txnId") or "").strip()
    status = str(payload.get("status") or "").upper()
    if not txn_id or status not in ("PAID", "PENDING", "CANCELLED"):
        return _secure_json({"ok": False, "message": "txn_id and status (PAID|PENDING|CANCELLED) required"}, 400)
    if len(txn_id) > 128:
        return _secure_json({"ok": False, "message": "txn_id too long"}, 400)

    method = str(payload.get("method") or "upi").strip().lower()
    if method not in ("upi", "cash"):
        method = "upi"

    grant = store.grant_access(
        txn_id=txn_id,
        interval=str(payload.get("interval") or "month")[:32],
        tier=str(payload.get("tier") or "")[:64],
        phone=str(payload.get("phone") or "")[:32],
        user_id=session.get("user_id"),
        customer_id=session.get("customer_id"),
        paid_until=payload.get("paid_until"),
        status=status,
    )
    # Public response only — no secrets, hashes, or internal URLs
    return _secure_json({
        "ok": True,
        "txn_id": txn_id,
        "status": status,
        "method": method,
        "grant": {
            "active": bool(grant.get("active")) if isinstance(grant, dict) else bool(grant),
            "paid_until": grant.get("paid_until") if isinstance(grant, dict) else None,
        } if isinstance(grant, dict) else {"active": bool(grant)},
        "entitlement": _entitlement_payload(store),
    })


@bp.post("/webhook")
def webhook():
    config, store, _ = _services()
    raw = request.get_data(cache=False)
    if not verify_signature(raw, request.headers.get("Paddle-Signature", ""),
                            config.paddle_webhook_secret, config.paddle_webhook_tolerance_seconds):
        return _secure_json({"success": False, "message": "Invalid signature"}, 401)
    try:
        payload = json.loads(raw)
    except ValueError:
        return _secure_json({"success": False, "message": "Invalid JSON"}, 400)

    event_id = payload.get("event_id")
    event_type = payload.get("event_type", "")
    data = payload.get("data") or {}
    if not event_id:
        return _secure_json({"success": False, "message": "Missing event_id"}, 400)
    if not store.mark_event_processed(event_id, event_type):
        return _secure_json({"success": True, "duplicate": True})

    try:
        if event_type in ("transaction.paid", "transaction.completed"):
            store.record_transaction(data)
        elif event_type.startswith("subscription."):
            store.record_subscription(data, payload.get("occurred_at"))
        elif event_type in ("adjustment.created", "adjustment.updated"):
            store.record_refund(data)
    except Exception:
        store.unmark_event(event_id)
        logger.exception("Failed to process webhook %s (%s)", event_id, event_type)
        return _secure_json({"success": False}, 500)

    logger.info("Processed Paddle webhook %s (%s)", event_id, event_type)
    return _secure_json({"success": True})
