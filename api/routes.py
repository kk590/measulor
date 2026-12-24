"""Web page, health check and pipeline job endpoints."""

import base64
import logging
import os
import uuid

import cv2
import numpy as np
from flask import Blueprint, current_app, jsonify, render_template, request, session
from werkzeug.utils import secure_filename

from .modules import photos
from .modules.frame_quality import assess_bgr
from .modules.keyframes import VIDEO_EXT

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


def _height_cm():
    """Optional known height. When omitted, height is estimated from pose."""
    raw = (request.form.get("height_cm") or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if value < 120 or value > 220:
        return None
    return value


def _save_video(file, upload_dir: str) -> str:
    name = secure_filename(file.filename or "clip.mp4")
    ext = name.rsplit(".", 1)[-1].lower()
    os.makedirs(upload_dir, exist_ok=True)
    path = os.path.join(upload_dir, f"{uuid.uuid4().hex}.{ext}")
    file.save(path)
    if os.path.getsize(path) == 0:
        os.remove(path)
        raise photos.PhotoError("Uploaded video is empty")
    return path


@bp.post("/api/camera/check")
def camera_check():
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

    # Height is optional. When omitted, MediaPipe Pose estimates it from the photo.
    height_cm = _height_cm()

    uploads = request.files.getlist("photos") or request.files.getlist("photo")
    video = request.files.get("video")
    if video and video.filename:
        uploads = list(uploads) + [video]
    if not uploads:
        return jsonify({"success": False, "message": "No photo or video provided"}), 400

    customer_id = session.get("customer_id")
    user_id = session.get("user_id")
    phone = session.get("phone")
    charge = None
    if config.require_payment:
        if not customer_id and not user_id:
            return jsonify({
                "success": False,
                "payment_required": True,
                "auth_required": not bool(user_id),
                "message": "Sign in with your phone, then activate a monthly or yearly plan",
            }), 402
        charge = store.consume(customer_id, user_id=user_id, phone=phone)
        if charge is None:
            return jsonify({
                "success": False,
                "payment_required": True,
                "message": "No active plan. Pay monthly or yearly (UPI/cash or card) to unlock scans",
            }), 402

    upload_dir = os.path.join(config.data_dir, "uploads")
    image_files = []
    paths = []
    try:
        for file in uploads:
            name = (file.filename or "").lower()
            file_ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
            if file_ext in VIDEO_EXT:
                paths.append(_save_video(file, upload_dir))
            else:
                image_files.append(file)
        if image_files:
            paths.extend(photos.save_uploads(image_files, upload_dir))
        if not paths:
            raise photos.PhotoError("No photo or video provided")
    except Exception as exc:
        if charge == "credit":
            store.refund_credit(customer_id)
        if isinstance(exc, photos.PhotoError):
            return jsonify({"success": False, "message": str(exc)}), 400
        raise

    job_id = job_service.create(_owner_id(), paths, customer_id, charge, height_cm)
    entitlement = store.summary_for_user(user_id, customer_id, phone)
    return jsonify({"success": True, "job_id": job_id, "entitlement": entitlement}), 202


@bp.get("/api/jobs/<job_id>")
def get_job(job_id):
    job = _ext()["jobs"].get(job_id, _owner_id())
    if job is None:
        return jsonify({"success": False, "message": "Job not found"}), 404
    return jsonify({"success": True, "job": job})
