"""Web page, health check and pipeline job endpoints."""

import base64
import logging
import os
import uuid

import cv2
import numpy as np
from flask import Blueprint, current_app, jsonify, render_template, request, session

from .modules import photos
from .modules.frame_quality import assess_bgr

logger = logging.getLogger(__name__)
bp = Blueprint("main", __name__)


def _ext():
    return current_app.extensions["measulor"]


def _owner_id() -> str:
    if "owner_id" not in session:
        session["owner_id"] = uuid.uuid4().hex
        session.permanent = True
    return session["owner_id"]


@bp.get("/")
def index():
    _owner_id()
    return render_template("index.html")


@bp.get("/pricing")
def pricing_page():
    _owner_id()
    return render_template("pricing.html")


@bp.get("/welcome")
def welcome_page():
    _owner_id()
    return render_template("welcome.html")


@bp.get("/capture")
def capture_page():
    _owner_id()
    return render_template("capture.html")


@bp.get("/health")
def health():
    from sqlalchemy import text
    try:
        with _ext()["engine"].connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Health check failed")
        return jsonify({"status": "error"}), 503
    return jsonify({"status": "ok"})


def _decode_data_url(payload: str):
    if "," in payload:
        payload = payload.split(",", 1)[1]
    raw = base64.b64decode(payload, validate=False)
    if len(raw) > 2_500_000:
        return None
    arr = np.frombuffer(raw, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


@bp.post("/api/camera/check")
def camera_check():
    """OpenCV lighting + pose framing for one live preview frame."""
    body = request.get_json(silent=True) or {}
    image_b64 = body.get("image") or ""
    if not image_b64:
        return jsonify({"success": False, "message": "Missing image"}), 400
    try:
        image = _decode_data_url(image_b64)
    except Exception:
        return jsonify({"success": False, "message": "Could not decode frame"}), 400
    if image is None:
        return jsonify({"success": False, "message": "Could not decode frame"}), 400
    try:
        report = assess_bgr(image)
    except Exception:
        logger.exception("camera check failed")
        return jsonify({"success": False, "message": "Frame check failed"}), 500
    report["success"] = True
    return jsonify(report)


@bp.post("/api/jobs")
def create_job():
    ext = _ext()
    config, store, job_service = ext["config"], ext["entitlements"], ext["jobs"]

    uploads = request.files.getlist("photos") or request.files.getlist("photo")
    if not uploads and request.files.get("video"):
        return jsonify({"success": False, "message": "Upload photos (JPG/PNG), not video"}), 400
    if not uploads:
        return jsonify({"success": False, "message": "No photo files provided"}), 400

    customer_id = session.get("customer_id")
    charge = None
    if config.require_payment:
        if not customer_id:
            return jsonify({"success": False, "payment_required": True,
                            "message": "Purchase a scan to continue"}), 402
        charge = store.consume(customer_id)
        if charge is None:
            return jsonify({"success": False, "payment_required": True,
                            "message": "No scans remaining. Purchase another scan to continue"}), 402

    try:
        photo_paths = photos.save_uploads(uploads, os.path.join(config.data_dir, "uploads"))
    except Exception as exc:
        if charge == "credit":
            store.refund_credit(customer_id)
        if isinstance(exc, photos.PhotoError):
            return jsonify({"success": False, "message": str(exc)}), 400
        raise

    job_id = job_service.create(_owner_id(), photo_paths, customer_id, charge)
    return jsonify({"success": True, "job_id": job_id, "entitlement": store.summary(customer_id)}), 202


@bp.get("/api/jobs/<job_id>")
def get_job(job_id):
    job = _ext()["jobs"].get(job_id, _owner_id())
    if job is None:
        return jsonify({"success": False, "message": "Job not found"}), 404
    return jsonify({"success": True, "job": job})
