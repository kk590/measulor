"""Lock every measurement to the height the tailor already knows.

The pose gives a shape. The entered height is the only metric anchor.
Widths and the 2πr circumferences scale with that same factor.
"""

from __future__ import annotations


class ScaleError(ValueError):
    pass


def lock(result: dict, known_cm: float) -> dict:
    known = float(known_cm)
    if known < 120 or known > 220:
        raise ScaleError("Height must be between 120 and 220 cm.")
    measurements = result.get("measurements") or {}
    raw = (measurements.get("height") or {}).get("value_cm")
    if not raw:
        raise ScaleError(
            "The photo did not show a full body, so the height you entered cannot set the scale."
        )
    raw = float(raw)
    factor = known / raw
    if factor < 0.65 or factor > 1.55:
        raise ScaleError(
            "That height does not match the person in the photo. Check the number or retake a full-body photo."
        )
    scaled = {}
    for name, item in measurements.items():
        value = float(item["value_cm"])
        if name == "height":
            scaled[name] = {"value_cm": round(known, 1), "method": "anchor"}
        else:
            scaled[name] = {"value_cm": round(value * factor, 1), "method": "measured"}
    result = dict(result)
    result["measurements"] = scaled
    result["scale"] = {
        "anchor": "height",
        "known_cm": round(known, 1),
        "pose_cm": round(raw, 1),
        "factor": round(factor, 4),
    }
    result["note"] = (
        "Scale is the height you entered. "
        "Chest, waist and hip are 2πr on the body widths from this photo, scaled with that height. "
        "No points are tapped."
    )
    return result
