"""Measulor V4.1. One Render CPU service. No GPU, no PyTorch, no RunPod."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from cloud import DepthEngine, height_formula, keep_person, measure_cloud, pixels_per_cm, scale_to_cm, xyz_from_depth

APP_DIR = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", "/tmp/measulor-v41"))
DATA.mkdir(parents=True, exist_ok=True)
STORE = DATA / "measurements.json"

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


def process_frames(paths: list[Path], height_cm: float, gender: str, cloth: str, body: str) -> dict:
    first = cv2.imread(str(paths[0]))
    if first is None:
        raise RuntimeError("Could not read the first frame")
    ppc, source = pixels_per_cm(first, height_cm)
    clouds = []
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
        pts = keep_person(xyz_from_depth(depth, intr))
        if len(pts):
            clouds.append(pts)
        tmp.unlink(missing_ok=True)
    if ENGINE.mode != "cpp" or not clouds:
        measured = height_formula(height_cm, cloth, body)
        return {
            "mode": "fallback",
            "note": "Fallback Mode - Approximate. The depth model is not loaded, so these are not a 3D slice.",
            "measurements": measured,
            "preview": [],
            "engine": ENGINE.mode,
        }
    cloud = np.concatenate(clouds, axis=0)
    if len(cloud) > 50000:
        cloud = cloud[:: max(1, len(cloud) // 50000)]
    cloud, scale = scale_to_cm(cloud, height_cm, ppc, source)
    measured = measure_cloud(cloud, gender, cloth, body)
    if measured["raw"].get("chest") is None:
        measured = height_formula(height_cm, cloth, body)
        mode = "fallback"
        note = "Fallback Mode - Approximate. The cloud had no usable chest slice."
    else:
        mode = "depth"
        note = "Depth slice on this video. Cutting sizes subtract a small cloth allowance. One trial fitting is still recommended for blouse and sherwani."
    step = max(1, len(cloud) // 2000)
    preview = np.round(cloud[::step][:2000], 1).tolist()
    return {
        "mode": mode,
        "note": note,
        "measurements": measured,
        "preview": preview,
        "engine": ENGINE.mode,
        "scale": scale,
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
    return {"status": "ok", "engine": ENGINE.mode}


@app.get("/measurements")
def measurements():
    return {"customers": _load()}


@app.post("/upload")
@app.post("/upload-video")
async def upload(
    name: str = Form(...),
    phone: str = Form(...),
    height_cm: float = Form(...),
    gender: str = Form("male"),
    cloth_type: str = Form("shirt"),
    body_type: str = Form("normal"),
    frames: list[UploadFile] = File(...),
):
    if height_cm < 120 or height_cm > 220:
        return {"ok": False, "message": "Height must be between 120 and 220 cm"}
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
        try:
            result = process_frames(paths, height_cm, gender, cloth_type, body_type)
        except Exception as exc:
            result = {
                "mode": "fallback",
                "note": "Fallback Mode - Approximate. " + str(exc)[:180],
                "measurements": height_formula(height_cm, cloth_type, body_type),
                "preview": [],
                "engine": ENGINE.mode,
            }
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
        "result": result,
    }
    rows = _load()
    rows.insert(0, row)
    _save(rows[:200])
    return {"ok": True, "customer": row}


MOCK_PRICES = {
    "INR": {
        "label": "India",
        "month": {"Starter": "₹199", "Pro": "₹499", "Advanced": "₹999"},
        "year": {"Starter": "₹1,990", "Pro": "₹4,990", "Advanced": "₹9,990"},
    }
}

TIERS = [
    {
        "name": "Starter",
        "description": "For a solo tailor trying photo intake.",
        "features": ["40 customer scans / month", "Camera turn guide", "Cutting sheet on screen"],
    },
    {
        "name": "Pro",
        "description": "For a shop that measures customers every day.",
        "features": ["Unlimited scans", "Saved customer list", "Priority support", "Best for a busy shop"],
        "highlighted": True,
    },
    {
        "name": "Advanced",
        "description": "For a design house with more than one seat.",
        "features": ["Everything in Pro", "Three seats", "Onboarding call"],
    },
]


def _static_page(name: str):
    page = APP_DIR / "static" / name
    if page.is_file():
        return FileResponse(page)
    return HTMLResponse("Missing " + name, status_code=500)


@app.get("/pricing")
def pricing_page():
    return _static_page("pricing.html")


@app.get("/welcome")
def welcome_page():
    return _static_page("welcome.html")


@app.get("/api/mock-pricing")
def mock_pricing():
    book = MOCK_PRICES["INR"]
    tiers = []
    for tier in TIERS:
        tiers.append({
            "name": tier["name"],
            "description": tier["description"],
            "features": tier["features"],
            "highlighted": bool(tier.get("highlighted")),
            "prices": {
                "month": book["month"][tier["name"]],
                "year": book["year"][tier["name"]],
            },
        })
    return {"mock": True, "country": book["label"], "currency": "INR", "tiers": tiers}


@app.get("/{full_path:path}")
def page_fallback(full_path: str):
    if full_path.startswith("static/"):
        target = APP_DIR / full_path
        if target.is_file():
            return FileResponse(target)
    return _page()
