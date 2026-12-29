#!/usr/bin/env python3
"""Depth / measurement engine for Kaggle / Modal / any GPU host.

Hardened for tunnel use:
- CORS open (Render is the client, not the browser)
- Max 12 frames, resize longest side to 480
- Pose model preloaded at startup (no cold-load per request)
- model_complexity=1 for speed
- /health reports uptime + last measure time
"""

from __future__ import annotations

import base64
import math
import os
import threading
import time
from typing import Dict, List, Optional

import cv2
import numpy as np
from flask import Flask, jsonify, request
from flask_cors import CORS

try:
    import mediapipe as mp
except ImportError:
    mp = None

API_KEY = (os.environ.get("DEPTH_ENGINE_API_KEY") or "").strip()
PORT = int(os.environ.get("PORT") or os.environ.get("DEPTH_ENGINE_PORT") or "8000")
MAX_FRAMES = int(os.environ.get("DEPTH_ENGINE_MAX_FRAMES") or "12")
MAX_SIDE = int(os.environ.get("DEPTH_ENGINE_MAX_SIDE") or "480")

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})

_pose_lock = threading.Lock()
_pose = None
_started_at = time.time()
_last_measure_at: Optional[float] = None
_measure_count = 0

NOSE, L_EAR, R_EAR = 0, 7, 8
L_SHOULDER, R_SHOULDER = 11, 12
L_HIP, R_HIP = 23, 24
L_ANKLE, R_ANKLE = 27, 28
L_HEEL, R_HEEL = 29, 30
L_FOOT, R_FOOT = 31, 32
L_WRIST, R_WRIST = 15, 16

_BOUNDS = {
    "height": (120.0, 220.0),
    "shoulder_width": (28.0, 65.0),
    "hip_width": (22.0, 55.0),
    "chest_circumference": (70.0, 180.0),
    "waist_circumference": (60.0, 170.0),
    "hip_circumference": (70.0, 180.0),
    "arm_length": (40.0, 90.0),
    "torso_length": (30.0, 75.0),
    "inseam": (50.0, 110.0),
    "leg_length": (60.0, 120.0),
}


def _auth_ok() -> bool:
    if not API_KEY:
        return True
    got = request.headers.get("X-API-Key") or ""
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        got = auth[7:].strip() or got
    return got == API_KEY


def _get_pose():
    global _pose
    if _pose is not None:
        return _pose
    with _pose_lock:
        if _pose is not None:
            return _pose
        if mp is None:
            raise RuntimeError("mediapipe not installed")
        # complexity 1 = faster; preload once at startup
        _pose = mp.solutions.pose.Pose(
            static_image_mode=True,
            model_complexity=1,
            enable_segmentation=False,
            min_detection_confidence=0.35,
        )
        # warm-up so first real request is not cold
        _pose.process(np.zeros((256, 192, 3), dtype=np.uint8))
        return _pose


def _resize(bgr: np.ndarray) -> np.ndarray:
    h, w = bgr.shape[:2]
    side = max(h, w)
    if side <= MAX_SIDE:
        return bgr
    scale = MAX_SIDE / float(side)
    return cv2.resize(bgr, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)


def _world_xyz(world, idx, min_vis=0.2):
    try:
        lm = world[idx]
        if getattr(lm, "visibility", 1.0) < min_vis:
            return None
        return np.array([lm.x, lm.y, lm.z], dtype=np.float64)
    except Exception:
        return None


def _dist(a, b):
    return float(np.linalg.norm(a - b))


def _seg(world, i, j):
    a, b = _world_xyz(world, i), _world_xyz(world, j)
    if a is None or b is None:
        return None
    cm = _dist(a, b) * 100.0
    return cm if 0 < cm < 250 else None


def _height(world):
    heads, feet = [], []
    for i in (NOSE, L_EAR, R_EAR):
        p = _world_xyz(world, i)
        if p is not None:
            heads.append(p[1])
    for i in (L_HEEL, R_HEEL, L_FOOT, R_FOOT, L_ANKLE, R_ANKLE):
        p = _world_xyz(world, i)
        if p is not None:
            feet.append(p[1])
    if not heads or not feet:
        return None
    return abs(max(heads) - min(feet)) * 100.0 + 8.0


def _waist_w(world):
    sides = []
    for sh, hip in ((L_SHOULDER, L_HIP), (R_SHOULDER, R_HIP)):
        a, b = _world_xyz(world, sh), _world_xyz(world, hip)
        if a is None or b is None:
            return None
        sides.append(a + 0.62 * (b - a))
    cm = _dist(sides[0], sides[1]) * 100.0
    return cm if 0 < cm < 80 else None


def _circ(diameter):
    if not diameter or diameter <= 0:
        return None
    return 2.0 * math.pi * (diameter / 2.0)


def _keep(name, cm, out):
    if cm is None:
        return
    lo, hi = _BOUNDS[name]
    if lo <= cm <= hi:
        out[name] = {"value_cm": round(float(cm), 1), "method": "depth_engine"}


def measure_one(bgr: np.ndarray) -> Optional[Dict]:
    bgr = _resize(bgr)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    pose = _get_pose()
    with _pose_lock:
        res = pose.process(rgb)
    if not res.pose_world_landmarks:
        return None
    world = res.pose_world_landmarks.landmark
    out: Dict = {}
    shoulder = _seg(world, L_SHOULDER, R_SHOULDER)
    hip = _seg(world, L_HIP, R_HIP)
    _keep("height", _height(world), out)
    _keep("shoulder_width", shoulder, out)
    _keep("hip_width", hip, out)
    _keep("chest_circumference", _circ(shoulder), out)
    _keep("waist_circumference", _circ(_waist_w(world)), out)
    _keep("hip_circumference", _circ(hip), out)
    arms = [c for c in (_seg(world, L_SHOULDER, L_WRIST), _seg(world, R_SHOULDER, R_WRIST)) if c]
    if arms:
        _keep("arm_length", float(np.mean(arms)), out)
    torso = [c for c in (_seg(world, L_SHOULDER, L_HIP), _seg(world, R_SHOULDER, R_HIP)) if c]
    if torso:
        _keep("torso_length", float(np.mean(torso)), out)
    inseam = [c for c in (_seg(world, L_HIP, L_ANKLE), _seg(world, R_HIP, R_ANKLE)) if c]
    if inseam:
        _keep("inseam", float(np.mean(inseam)), out)
    if "height" not in out:
        return None
    return out


def measure_bgr_list(images: List[np.ndarray]) -> Dict:
    best = None
    for img in images[:MAX_FRAMES]:
        m = measure_one(img)
        if m and (best is None or len(m) > len(best)):
            best = m
    if not best:
        raise ValueError("No full body detected — use a clear A-pose photo, head to feet")
    height = best.get("height", {}).get("value_cm")
    return {
        "success": True,
        "unit": "cm",
        "confidence": "high" if len(best) >= 8 else "medium",
        "photos_used": min(len(images), MAX_FRAMES),
        "measurements": best,
        "scale": {
            "anchor": "pose",
            "pose_cm": height,
            "known_cm": None,
            "factor": 1.0,
        },
        "note": "Measured on remote depth engine (fast MediaPipe baseline).",
        "engine": "kaggle_depth",
    }


def _decode_b64(s: str) -> Optional[np.ndarray]:
    try:
        if "," in s:
            s = s.split(",", 1)[1]
        raw = base64.b64decode(s)
        arr = np.frombuffer(raw, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        return None


@app.get("/health")
def health():
    return jsonify({
        "status": "ok",
        "service": "measulor-depth-engine",
        "auth_required": bool(API_KEY),
        "mediapipe": mp is not None,
        "model_loaded": _pose is not None,
        "uptime_sec": int(time.time() - _started_at),
        "measure_count": _measure_count,
        "last_measure_ago_sec": (
            None if _last_measure_at is None else int(time.time() - _last_measure_at)
        ),
        "max_frames": MAX_FRAMES,
        "max_side": MAX_SIDE,
    })


@app.post("/v1/measure")
def measure():
    global _last_measure_at, _measure_count
    if not _auth_ok():
        return jsonify({"success": False, "message": "Unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    images_b64 = body.get("images") or []
    if not images_b64:
        return jsonify({"success": False, "message": "images[] required"}), 400
    images = []
    for item in images_b64[:MAX_FRAMES]:
        img = _decode_b64(item)
        if img is not None:
            images.append(img)
    if not images:
        return jsonify({"success": False, "message": "Could not decode any image"}), 400
    try:
        t0 = time.time()
        result = measure_bgr_list(images)
        result["elapsed_sec"] = round(time.time() - t0, 2)
        _last_measure_at = time.time()
        _measure_count += 1
        return jsonify(result)
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 422


def _preload():
    try:
        _get_pose()
        print("Pose model preloaded")
    except Exception as exc:
        print("Pose preload failed:", exc)


if __name__ == "__main__":
    _preload()
    print(f"Depth engine listening on 0.0.0.0:{PORT}")
    app.run(host="0.0.0.0", port=PORT, threaded=True)
