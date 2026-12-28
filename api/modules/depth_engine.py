"""Remote depth / measurement engine client.

Run heavy models on Kaggle (GPU). Expose them with a Cloudflare quick tunnel
and set DEPTH_ENGINE_URL on Render to that https://….trycloudflare.com URL.

Render stays light: it uploads photos, receives measurements JSON, falls back
to local MediaPipe if the tunnel is down.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)


def configured() -> bool:
    return bool((os.environ.get("DEPTH_ENGINE_URL") or "").strip())


def _base_url() -> str:
    return (os.environ.get("DEPTH_ENGINE_URL") or "").strip().rstrip("/")


def _api_key() -> str:
    return (os.environ.get("DEPTH_ENGINE_API_KEY") or "").strip()


def _timeout() -> float:
    try:
        return float(os.environ.get("DEPTH_ENGINE_TIMEOUT") or "90")
    except ValueError:
        return 90.0


def _encode_image(image: np.ndarray) -> str:
    ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok:
        raise RuntimeError("Could not encode image for depth engine")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def measure_images(images: List[np.ndarray]) -> Tuple[bool, Dict[str, Any], str]:
    """Call remote engine. Returns (ok, result_dict, error_message)."""
    url = _base_url()
    if not url:
        return False, {}, "DEPTH_ENGINE_URL is not set"

    payload = {
        "images": [_encode_image(img) for img in images if img is not None and getattr(img, "size", 0)],
        "unit": "cm",
    }
    if not payload["images"]:
        return False, {}, "No images to send to depth engine"

    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Measulor-Render/1.0",
    }
    key = _api_key()
    if key:
        headers["X-API-Key"] = key
        headers["Authorization"] = f"Bearer {key}"

    endpoint = f"{url}/v1/measure"
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=_timeout()) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 400:
                return False, {}, f"Depth engine HTTP {resp.status}: {raw[:300]}"
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        logger.warning("Depth engine HTTP %s: %s", exc.code, detail)
        return False, {}, f"Depth engine HTTP {exc.code}: {detail}"
    except urllib.error.URLError as exc:
        logger.warning("Depth engine unreachable: %s", exc.reason)
        return False, {}, f"Depth engine unreachable (is the Cloudflare tunnel up?): {exc.reason}"
    except Exception as exc:
        logger.exception("Depth engine call failed")
        return False, {}, str(exc)

    if not isinstance(data, dict):
        return False, {}, "Depth engine returned non-object JSON"
    if data.get("success") is False:
        return False, {}, data.get("message") or data.get("error") or "Depth engine rejected the job"

    measurements = data.get("measurements")
    if not isinstance(measurements, dict) or not measurements:
        return False, {}, "Depth engine returned no measurements"

    # Normalise to Measulor shape
    normalised: Dict[str, dict] = {}
    for name, value in measurements.items():
        if isinstance(value, dict) and "value_cm" in value:
            normalised[str(name)] = {
                "value_cm": round(float(value["value_cm"]), 1),
                "method": str(value.get("method") or "depth_engine"),
            }
        else:
            try:
                normalised[str(name)] = {
                    "value_cm": round(float(value), 1),
                    "method": "depth_engine",
                }
            except (TypeError, ValueError):
                continue

    if not normalised:
        return False, {}, "Depth engine measurements could not be parsed"

    result = {
        "unit": data.get("unit") or "cm",
        "confidence": data.get("confidence") or "medium",
        "photos_used": data.get("photos_used") or len(payload["images"]),
        "note": data.get("note")
        or "Measured by remote depth engine (Kaggle via Cloudflare tunnel).",
        "measurements": normalised,
        "engine": "remote_depth",
        "depth_engine_url": url,
    }
    if data.get("scale"):
        result["scale"] = data["scale"]
    return True, result, ""


def health() -> Dict[str, Any]:
    url = _base_url()
    if not url:
        return {"configured": False, "ok": False, "message": "DEPTH_ENGINE_URL not set"}
    req = urllib.request.Request(
        f"{url}/health",
        headers={"User-Agent": "Measulor-Render/1.0", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=min(15.0, _timeout())) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = {"raw": raw[:200]}
            return {"configured": True, "ok": 200 <= resp.status < 300, "url": url, "response": data}
    except Exception as exc:
        return {"configured": True, "ok": False, "url": url, "message": str(exc)}
