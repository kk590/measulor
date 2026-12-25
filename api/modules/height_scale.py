"""Deprecated: typed height is no longer used.

Height is estimated from MediaPipe Pose world landmarks in
`photo_measurements.py` (head to feet). This module is kept only so
older imports do not break; new code must not call `lock()`.
"""

from __future__ import annotations


class ScaleError(ValueError):
    pass


def lock(result: dict, known_cm: float) -> dict:
    """No-op compatibility shim. Prefer pose-estimated height."""
    del known_cm
    result = dict(result)
    measurements = dict(result.get("measurements") or {})
    pose_cm = (measurements.get("height") or {}).get("value_cm")
    result["scale"] = {
        "anchor": "pose",
        "known_cm": None,
        "pose_cm": round(float(pose_cm), 1) if pose_cm else None,
        "factor": 1.0,
    }
    result["note"] = (
        "Height estimated from MediaPipe Pose (head to feet). "
        "Chest, waist and hip are 2πr on the body widths from this photo. "
        "No points are tapped."
    )
    return result
