"""Measulor V4 CPU app. 3D runs on RunPod. This process only stores and forwards."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

APP_DIR = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", "/tmp/measulor-v4"))
DATA.mkdir(parents=True, exist_ok=True)
STORE = DATA / "measurements.json"

app = FastAPI(title="Measulor V4")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")


def _load() -> list:
    if not STORE.exists():
        return []
    try:
        return json.loads(STORE.read_text())
    except json.JSONDecodeError:
        return []


def _save(rows: list) -> None:
    STORE.write_text(json.dumps(rows))


def _fallback(height_cm: float, cloth_type: str, body_type: str) -> dict:
    """Used only when the GPU service is down. Not a 3D measurement."""
    h = float(height_cm)
    shoulder = h * 0.25
    chest = shoulder * 2.8 - 4.0
    waist = chest * 0.86
    hip = chest * 0.98
    cloth = (cloth_type or "shirt").lower()
    off = 1.0 if cloth in {"blouse", "sherwani", "suit"} else 2.0
    if (body_type or "").lower() == "heavy":
        off += 1.0
    raw = {
        "chest": round(chest, 1),
        "waist": round(waist, 1),
        "hip": round(hip, 1),
        "neck": round(h * 0.21, 1),
        "shoulder": round(shoulder, 1),
        "sleeve": round(h * 0.36, 1),
        "pant_length": round(h * 0.45, 1),
    }
    final = {k: round(v - off, 1) if k in {"chest", "waist", "hip", "neck"} else v for k, v in raw.items()}
    return {
        "mode": "fallback",
        "note": "Fallback Mode - Approximate. The 3D server was unavailable. These are not mesh slices.",
        "measurements": {"raw": raw, "final": final, "method": "height-fallback"},
    }


def _call_runpod(payload: dict) -> dict:
    endpoint = os.environ.get("RUNPOD_ENDPOINT", "").strip()
    key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not endpoint or not key:
        raise RuntimeError("RUNPOD_ENDPOINT or RUNPOD_API_KEY is not set")
    response = requests.post(
        endpoint,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"input": payload},
        timeout=90,
    )
    response.raise_for_status()
    body = response.json()
    # RunPod runsync wraps the handler return value under output.
    output = body.get("output", body)
    if not isinstance(output, dict) or not output.get("ok"):
        raise RuntimeError(output.get("error") if isinstance(output, dict) else "GPU job failed")
    output["mode"] = "3d"
    return output


@app.get("/")
def index():
    return FileResponse(APP_DIR / "static" / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/measurements")
def measurements():
    return {"customers": _load()}


@app.post("/measure-light-fallback")
def measure_light_fallback(height_cm: float = Form(...), cloth_type: str = Form("shirt"), body_type: str = Form("normal")):
    if height_cm < 120 or height_cm > 220:
        return {"ok": False, "message": "Height must be between 120 and 220 cm"}
    return {"ok": True, **_fallback(height_cm, cloth_type, body_type)}


@app.post("/upload-video")
async def upload_video(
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
    if not frames:
        return {"ok": False, "message": "No keyframes uploaded"}
    encoded = []
    for item in frames[:15]:
        data = await item.read()
        if not data:
            continue
        import base64
        encoded.append(base64.b64encode(data).decode("ascii"))
    if len(encoded) < 1:
        return {"ok": False, "message": "Keyframes were empty"}
    payload = {
        "frames": encoded,
        "height_cm": height_cm,
        "gender": gender,
        "cloth_type": cloth_type,
        "body_type": body_type,
    }
    try:
        result = _call_runpod(payload)
    except Exception as exc:
        result = _fallback(height_cm, cloth_type, body_type)
        result["gpu_error"] = str(exc)[:300]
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
