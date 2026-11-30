"""Circumference from a real 3D slice, not a photo width times a constant."""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

# SMPL 24-joint layout.
PELVIS, L_HIP, R_HIP, SPINE1 = 0, 1, 2, 3
L_KNEE, R_KNEE, SPINE2 = 4, 5, 6
L_ANKLE, R_ANKLE, SPINE3 = 7, 8, 9
NECK = 12
L_SHOULDER, R_SHOULDER = 16, 17
L_ELBOW, R_ELBOW = 18, 19
L_WRIST, R_WRIST = 20, 21


def _hull(pts: np.ndarray) -> np.ndarray:
    pts = np.unique(np.round(pts, 3), axis=0)
    if len(pts) < 3:
        return pts
    pts = pts[np.lexsort((pts[:, 1], pts[:, 0]))]

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in pts[::-1]:
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.array(lower[:-1] + upper[:-1], dtype=float)


def _perimeter(ring: np.ndarray) -> float:
    if len(ring) < 3:
        return 0.0
    d = np.diff(np.vstack([ring, ring[:1]]), axis=0)
    return float(np.sqrt((d ** 2).sum(axis=1)).sum())


def _ellipse_circ(pts: np.ndarray) -> Optional[float]:
    if len(pts) < 6:
        return None
    c = pts.mean(axis=0)
    x = pts - c
    cov = (x.T @ x) / max(len(pts) - 1, 1)
    vals = np.clip(np.linalg.eigvalsh(cov), 0, None)
    # 2-sigma axes of the point cloud, in cm.
    a = 2.0 * math.sqrt(float(vals[-1]))
    b = 2.0 * math.sqrt(float(vals[0])) if len(vals) > 1 else a
    if a <= 0 or b <= 0:
        return None
    return math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b)))


def measure_circumference(vertices: np.ndarray, y_height: float, method: str = "polygon") -> Optional[float]:
    """Slice the mesh at y +/- 1 cm and measure the XZ loop."""
    if vertices is None or len(vertices) < 10:
        return None
    verts = np.asarray(vertices, dtype=float)
    slab = None
    for band in (1.0, 2.0, 3.5):
        mask = np.abs(verts[:, 1] - y_height) <= band
        if int(mask.sum()) >= 12:
            slab = verts[mask][:, [0, 2]]
            break
    if slab is None:
        return None
    if method == "ellipse":
        value = _ellipse_circ(slab)
    else:
        value = _perimeter(_hull(slab))
    if value is None or value < 20 or value > 220:
        return None
    return float(value)


def _min_in_window(vertices, y0: float, half: float = 5.0, method: str = "polygon") -> Optional[float]:
    best = None
    y = y0 - half
    while y <= y0 + half:
        value = measure_circumference(vertices, y, method=method)
        if value is not None and (best is None or value < best):
            best = value
        y += 1.0
    return best


def _dist(a, b) -> float:
    return float(np.linalg.norm(np.asarray(a, dtype=float) - np.asarray(b, dtype=float)))


def measure_body(vertices: np.ndarray, joints: np.ndarray, gender: str, cloth_type: str, body_type: str) -> dict:
    """vertices and joints are already in centimetres."""
    g = (gender or "male").lower()
    cloth = (cloth_type or "shirt").lower()
    body = (body_type or "normal").lower()
    j = np.asarray(joints, dtype=float)
    neck_y = float(j[NECK, 1])
    shoulder_y = float((j[L_SHOULDER, 1] + j[R_SHOULDER, 1]) / 2.0)
    hip_y = float((j[L_HIP, 1] + j[R_HIP, 1]) / 2.0)
    chest_drop = 10.0 if g == "female" else 12.0
    chest_y = shoulder_y - chest_drop
    waist_y = float(j[SPINE1, 1]) - 2.0
    bust_cloth = cloth in {"blouse", "sherwani"}
    method = "ellipse" if bust_cloth else "polygon"
    if bust_cloth:
        chest_y -= 2.0

    raw = {
        "chest": measure_circumference(vertices, chest_y, method=method),
        "waist": _min_in_window(vertices, waist_y, method=method),
        "hip": measure_circumference(vertices, hip_y, method=method),
        "neck": measure_circumference(vertices, neck_y, method="ellipse"),
        "shoulder": _dist(j[L_SHOULDER], j[R_SHOULDER]),
        "sleeve": _dist(j[L_SHOULDER], j[L_ELBOW]) + _dist(j[L_ELBOW], j[L_WRIST]),
        "pant_length": _dist(j[L_HIP], j[L_ANKLE]),
    }
    if raw["neck"] is not None:
        raw["neck"] = raw["neck"] * 0.9

    cloth_off = 1.0 if cloth in {"blouse", "sherwani", "suit"} else 2.0
    body_off = 1.0 if body == "heavy" else 0.0
    # Lengths are not reduced for cloth thickness. Girths are.
    girths = {"chest", "waist", "hip", "neck"}
    final = {}
    for key, value in raw.items():
        if value is None:
            final[key] = None
        elif key in girths:
            final[key] = round(value - cloth_off - body_off, 1)
        else:
            final[key] = round(value, 1)
        if raw[key] is not None:
            raw[key] = round(raw[key], 1)
    return {"raw": raw, "final": final, "method": method, "cloth_offset_cm": cloth_off, "body_offset_cm": body_off}
