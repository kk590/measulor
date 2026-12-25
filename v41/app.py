"""Measulor V4.1. One Render CPU service. No GPU, no PyTorch, no RunPod."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from cloud import (
    DepthEngine,
    body_mesh,
    estimate_height_cm,
    height_formula,
    measure_cloud,
    pixels_per_cm,
    scale_to_cm,
    spin_cloud,
)

APP_DIR = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", "/tmp/measulor-v41"))
DATA.mkdir(parents=True, exist_ok=True)
STORE = DATA / "measurements.json"
SHOPS = DATA / "shops.json"
PAYMENTS = DATA / "payments.json"
STATS = DATA / "stats.json"
SCAN_LIMIT = {"Starter": 40, "Pro": None, "Advanced": None, "Admin": None}
SEAT_LIMIT = {"Starter": 1, "Pro": 1, "Advanced": 3, "Admin": 3}
FULL = {"Pro", "Advanced", "Admin"}

app = FastAPI(title="Measulor V4.1")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
ENGINE = DepthEngine()


def _load() -> list:
    if not STORE.exists():
        return []
    try:
        return json.loads(STORE.read_text())
    except json.JSONDecodeError:
        return []


def _save(rows: list) -> None:
    STORE.write_text(json.dumps(rows))


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _load_shops() -> dict:
    if not SHOPS.exists():
        return {}
    try:
        data = json.loads(SHOPS.read_text())
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_shops(shops: dict) -> None:
    SHOPS.write_text(json.dumps(shops))


def _scan_count() -> int:
    if STATS.is_file():
        try:
            return int(json.loads(STATS.read_text()).get("scans", 0))
        except (json.JSONDecodeError, TypeError, ValueError):
            return len(_load())
    return len(_load())


def _record_scan(saved_count: int) -> int:
    if STATS.is_file():
        try:
            count = int(json.loads(STATS.read_text()).get("scans", 0)) + 1
        except (json.JSONDecodeError, TypeError, ValueError):
            count = saved_count
    else:
        count = saved_count
    STATS.write_text(json.dumps({"scans": count}))
    return count


def _admin_password() -> str:
    return os.environ.get("ADMIN_PASSWORD") or os.environ.get("ADMIN_CODE", "measulor-demo")


def _password_matches(got: str, expected: str) -> bool:
    return hmac.compare_digest(
        hashlib.sha256(got.encode()).digest(),
        hashlib.sha256(expected.encode()).digest(),
    )


def _admin_cookie_value() -> str:
    secret = os.environ.get("SECRET_KEY", "measulor-admin")
    return hmac.new(secret.encode(), b"measulor-admin", hashlib.sha256).hexdigest()


def _admin_ok(request: Request) -> bool:
    got = request.cookies.get("measulor_admin", "")
    if not got:
        return False
    return hmac.compare_digest(got, _admin_cookie_value())


def _shop_view(shop_id: str, shop: dict) -> dict:
    plan = shop.get("plan") or "Starter"
    limit = SCAN_LIMIT.get(plan, 40)
    used = int(shop.get("usage", {}).get(_month(), 0))
    return {
        "shop_id": shop_id,
        "email": shop.get("email") or "",
        "plan": plan,
        "interval": shop.get("interval") or "month",
        "scans_used": used,
        "scan_limit": limit,
        "scans_left": None if limit is None else max(0, limit - used),
        "seats": shop.get("seats") or [],
        "seat_limit": SEAT_LIMIT.get(plan, 1),
        "saved_list": plan in FULL,
        "priority_support": plan in FULL,
        "onboarding": plan in {"Advanced", "Admin"},
        "onboarding_request": shop.get("onboarding"),
        "paid_until": shop.get("paid_until"),
    }


def process_frames(paths: list[Path], height_cm: float, gender: str, cloth: str, body: str) -> dict:
    first = cv2.imread(str(paths[0]))
    if first is None:
        raise RuntimeError("Could not read the first frame")
    ppc, source = pixels_per_cm(first, height_cm)
    clouds = []
    face_count = 0
    for path in paths:
        image = cv2.imread(str(path))
        if image is None:
            continue
        image = cv2.resize(image, (518, 518))
        tmp = path.with_suffix(".518.jpg")
        cv2.imwrite(str(tmp), image)
        depth, intr = ENGINE.depth(str(tmp), image.shape[:2])
        if depth.shape[:2] != image.shape[:2]:
            depth = cv2.resize(depth, (image.shape[1], image.shape[0]))
        verts, faces = body_mesh(depth, intr)
        if len(verts):
            clouds.append(spin_cloud(verts, len(clouds), max(len(paths), 1)))
            face_count += faces
        tmp.unlink(missing_ok=True)
    if ENGINE.mode == "none" or not clouds:
        measured = height_formula(height_cm, cloth, body)
        return {
            "mode": "fallback",
            "note": "Fallback Mode - Approximate. The depth model is not loaded, so these are not a 3D mesh.",
            "measurements": measured,
            "preview": [],
            "engine": ENGINE.mode,
            "mesh": {"vertices": 0, "faces": 0},
        }
    cloud = np.concatenate(clouds, axis=0)
    if len(cloud) > 50000:
        cloud = cloud[:: max(1, len(cloud) // 50000)]
    cloud, scale = scale_to_cm(cloud, height_cm, ppc, source)
    measured = measure_cloud(cloud, gender, cloth, body)
    if measured["raw"].get("chest") is None:
        mode = "mesh"
        note = "3D mesh was built from the turn, but the chest slice was too thin. Retake with head and feet in frame."
    else:
        mode = "mesh"
        note = "3D mesh from Depth Anything V2, scaled to pose-estimated height (MediaPipe). Girths are a slice of that mesh, not a tape."
    step = max(1, len(cloud) // 2000)
    preview = np.round(cloud[::step][:2000], 1).tolist()
    return {
        "mode": mode,
        "note": note,
        "measurements": measured,
        "preview": preview,
        "engine": ENGINE.mode,
        "scale": scale,
        "mesh": {"vertices": int(len(cloud)), "faces": int(face_count)},
    }


def _page():
    page = APP_DIR / "static" / "index.html"
    if page.is_file():
        return FileResponse(page)
    return {"ok": False, "message": "The page file is missing from this image."}


@app.get("/")
def index():
    return _page()


@app.get("/health")
def health():
    return {"status": "ok", "engine": ENGINE.mode, "scans": _scan_count()}


@app.get("/scans")
def scans():
    return {"scans": _scan_count()}


@app.get("/measurements")
def measurements(shop_id: str = ""):
    shop = _load_shops().get(shop_id) if shop_id else None
    if not shop:
        return {"customers": [], "locked": True, "message": "Choose a plan to use the shop tools."}
    info = _shop_view(shop_id, shop)
    if not info["saved_list"]:
        return {
            "customers": [],
            "locked": True,
            "message": "Saved customer list is on Pro. This plan still shows the cutting sheet.",
            "shop": info,
        }
    rows = [row for row in _load() if row.get("shop_id") == shop_id][:12]
    return {"customers": rows, "locked": False, "shop": info}


@app.post("/upload")
@app.post("/upload-video")
async def upload(
    request: Request,
    name: str = Form(...),
    phone: str = Form(...),
    height_cm: float = Form(None),
    gender: str = Form("male"),
    cloth_type: str = Form("shirt"),
    body_type: str = Form("normal"),
    shop_id: str = Form(""),
    frames: list[UploadFile] = File(...),
):
    # Height is optional: estimated from MediaPipe Pose on the first frame.
    shops = _load_shops()
    shop = shops.get(shop_id) if shop_id else None
    if shop_id and not shop and not _admin_ok(request):
        return {"ok": False, "message": "Choose a plan before measuring.", "redirect": "/pricing"}
    if shop:
        plan = shop.get("plan") or "Starter"
        limit = SCAN_LIMIT.get(plan, 40)
        used = int(shop.get("usage", {}).get(_month(), 0))
        if limit is not None and used >= limit:
            return {"ok": False, "message": "Starter includes 40 scans this month. Pro has unlimited scans."}
        shop.setdefault("usage", {})[_month()] = used + 1
        shops[shop_id] = shop
        _save_shops(shops)
    job = DATA / uuid.uuid4().hex
    job.mkdir(parents=True, exist_ok=True)
    paths = []
    try:
        for index, item in enumerate(frames[:15]):
            data = await item.read()
            if not data:
                continue
            path = job / f"{index:02d}.jpg"
            path.write_bytes(data)
            paths.append(path)
        if not paths:
            return {"ok": False, "message": "No frames uploaded"}
        first = cv2.imread(str(paths[0]))
        estimated = estimate_height_cm(first) if first is not None else None
        if height_cm is None or not (120 <= float(height_cm) <= 220):
            height_cm = estimated if estimated is not None else 170.0
        else:
            height_cm = float(height_cm)
        try:
            result = process_frames(paths, height_cm, gender, cloth_type, body_type)
            if estimated is not None:
                result = dict(result)
                result["height_source"] = "mediapipe"
                result["height_cm"] = estimated
            else:
                result = dict(result)
                result["height_source"] = "default" if height_cm == 170.0 else "provided"
                result["height_cm"] = height_cm
        except Exception as exc:
            if ENGINE.mode == "none":
                result = {
                    "mode": "fallback",
                    "note": "Fallback Mode - Approximate. " + str(exc)[:180],
                    "measurements": height_formula(height_cm, cloth_type, body_type),
                    "preview": [],
                    "engine": ENGINE.mode,
                    "mesh": {"vertices": 0, "faces": 0},
                    "height_cm": height_cm,
                    "height_source": "mediapipe" if estimated else "default",
                }
            else:
                return {"ok": False, "message": "The 3D mesh could not be measured. " + str(exc)[:180]}
    finally:
        for path in job.glob("*"):
            path.unlink(missing_ok=True)
        job.rmdir()
    row = {
        "id": uuid.uuid4().hex[:12],
        "name": name.strip()[:80],
        "phone": phone.strip()[:20],
        "height_cm": height_cm,
        "gender": gender,
        "cloth_type": cloth_type,
        "body_type": body_type,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "shop_id": shop_id,
        "result": result,
    }
    rows = _load()
    rows.insert(0, row)
    kept = rows[:200]
    _save(kept)
    _record_scan(len(rows))
    return {"ok": True, "customer": row, "scans": _scan_count()}
