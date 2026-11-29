"""Live-frame quality for the shop camera.

Shady means a lighting problem, not suspicious content:
  underexposed, overexposed, backlit, or very flat contrast.

Cropped means the person is cut off or too small in frame.
Person extent comes from MediaPipe pose landmarks.
"""

from __future__ import annotations

import cv2
import numpy as np

from .photo_measurements import _ensure_bgr_u8, _pose_once, _to_rgb_uint8, _xy

_NOSE = 0
_ANKLES = (27, 28, 29, 30, 31, 32)


def _lighting(gray: np.ndarray) -> dict:
    mean = float(np.mean(gray))
    std = float(np.std(gray))
    h = gray.shape[0]
    top = float(np.mean(gray[: max(1, h // 5), :]))
    mid = float(np.mean(gray[h // 5 : 4 * h // 5, :]))
    issues = []
    if mean < 70:
        issues.append("Too dark (shady). Face the room lights.")
    if mean > 210:
        issues.append("Too bright / washed out. Step out of direct glare.")
    if top - mid > 55 and mid < 130:
        issues.append("Backlit. Do not stand in front of a bright window.")
    if std < 22:
        issues.append("Very flat light. Move closer to a stronger, even light.")
    return {
        "ok": not issues,
        "mean_luma": round(mean, 1),
        "contrast": round(std, 1),
        "issues": issues,
    }


def _framing(landmarks, w: int, h: int) -> dict:
    if landmarks is None:
        return {
            "ok": False,
            "person": False,
            "issues": ["No full body detected. Step back so head and feet are in frame."],
        }
    nose = _xy(landmarks, _NOSE, w, h, min_vis=0.2)
    feet = []
    for i in _ANKLES:
        p = _xy(landmarks, i, w, h, min_vis=0.15)
        if p is not None:
            feet.append(p)
    ys = []
    if nose is not None:
        ys.append(float(nose[1]))
    ys.extend(float(p[1]) for p in feet)
    if len(ys) < 2:
        return {
            "ok": False,
            "person": True,
            "issues": ["Body is cropped or unclear. Keep head and feet inside the guide."],
        }
    top_y = min(ys) / h
    bot_y = max(ys) / h
    span = bot_y - top_y
    issues = []
    if top_y < 0.03:
        issues.append("Head is cropped. Tilt the camera up or step back.")
    if bot_y > 0.97:
        issues.append("Feet are cropped. Tilt the camera down or step back.")
    if span < 0.55:
        issues.append("Person is too small or cut off. Move back until the body fills the guide.")
    return {"ok": not issues, "person": True, "span": round(span, 2), "issues": issues}


def assess_bgr(image: np.ndarray) -> dict:
    bgr = _ensure_bgr_u8(image)
    h, w = bgr.shape[:2]
    scale = 640 / float(max(h, w))
    if scale < 1:
        bgr = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    light = _lighting(gray)
    try:
        landmarks, _world = _pose_once(_to_rgb_uint8(bgr))
    except Exception:
        landmarks = None
    frame = _framing(landmarks, w, h)
    ready = bool(light["ok"] and frame["ok"])
    tips = light["issues"] + frame["issues"]
    return {
        "ready": ready,
        "shady": not light["ok"],
        "cropped": not frame["ok"],
        "lighting": light,
        "framing": frame,
        "instructions": tips or ["Good frame. Hold still and capture."],
    }
