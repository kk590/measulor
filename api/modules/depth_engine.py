"""Remote depth / measurement engine client (Render -> tunnel / permanent GPU URL).

Always prefer small payloads: max 12 frames, longest side 480px, JPEG q85.
Call is only from the background job worker (never from the HTTP request path),
so the mobile client only polls job_id and never waits on the tunnel.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

MAX_FRAMES = int(os.environ.get("DEPTH_ENGINE_MAX_FRAMES") or "12")
MAX_SIDE = int(os.environ.get("DEPTH_ENGINE_MAX_SIDE") or "480")
JPEG_QUALITY = int(os.environ.get("DEPTH_ENGINE_JPEG_QUALITY") or "85")

# Cached health so we can skip dead tunnels quickly
_last_health: Dict[str, Any] = {"ok": None, "at": 0.0, "message": ""}
_HEALTH_TTL = 30.0


def configured() -> bool:
    return bool((os.environ.get("DEPTH_ENGINE_URL") or "").strip())


def _base_url() -> str:
    return (os.environ.get("DEPTH_ENGINE_URL") or "").strip().rstrip("/")


def _api_key() -> str:
    return (os.environ.get("DEPTH_ENGINE_API_KEY") or "").strip()


def _timeout() -> float:
    try:
        return float(os.environ.get("DEPTH_ENGINE_TIMEOUT") or "45")
    except ValueError:
        return 45.0


def _resize(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    side = max(h, w)
    if side <= MAX_SIDE:
        return image
    scale = MAX_SIDE / float(side)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    return cv2.resize(image, (nw, nh), interpolation=cv2.INTER_AREA)


def _encode_image(image: np.ndarray) -> str:
    img = _resize(image)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
    if not ok:
        raise RuntimeError("Could not encode image for depth engine")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _prepare_images(images: List[np.ndarray]) -> List[str]:
    out: List[str] = []
    for img in images:
        if img is None or getattr(img, "size", 0) == 0:
            continue
        out.append(_encode_image(img))
        if len(out) >= MAX_FRAMES:
            break
    return out


def _headers() -> Dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Measulor-Render/1.1",
    }
    key = _api_key()
    if key:
        headers["X-API-Key"] = key
        headers["Authorization"] = f"Bearer {key}"
    return headers


def health(force: bool = False) -> Dict[str, Any]:
    global _last_health
    url = _base_url()
    if not url:
        return {"configured": False, "ok": False, "message": "DEPTH_ENGINE_URL not set"}

    now = time.monotonic()
    if (
        not force
        and _last_health.get("ok") is not None
        and (now - float(_last_health.get("at") or 0)) < _HEALTH_TTL
    ):
        return {
            "configured": True,
            "ok": bool(_last_health["ok"]),
            "url": url,
            "cached": True,
            "message": _last_health.get("message") or "",
            "response": _last_health.get("response"),
        }

    req = urllib.request.Request(
        f"{url}/health",
        headers={"User-Agent": "Measulor-Render/1.1", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=min(8.0, _timeout())) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = {"raw": raw[:200]}
            ok = 200 <= resp.status < 300
            _last_health = {"ok": ok, "at": now, "message": "", "response": data}
            return {"configured": True, "ok": ok, "url": url, "response": data}
    except Exception as exc:
        msg = str(exc)
        _last_health = {"ok": False, "at": now, "message": msg, "response": None}
        return {
            "configured": True,
            "ok": False,
            "url": url,
            "message": (
                "GPU / depth engine offline (tunnel dead or Kaggle session ended). "
                f"Detail: {msg}"
            ),
        }


def measure_images(images: List[np.ndarray]) -> Tuple[bool, Dict[str, Any], str]:
    """Call remote engine with a compact payload. Returns (ok, result, error)."""
    url = _base_url()
    if not url:
        return False, {}, "DEPTH_ENGINE_URL is not set"

    # Fast fail if recent health check failed
    h = health(force=False)
    if h.get("configured") and h.get("ok") is False:
        # one forced retry in case tunnel just came back
        h = health(force=True)
        if not h.get("ok"):
            return False, {}, h.get("message") or "GPU offline — start Kaggle tunnel and update DEPTH_ENGINE_URL"

    encoded = _prepare_images(images)
    if not encoded:
        return False, {}, "No images to send to depth engine"

    payload = {"images": encoded, "unit": "cm", "max_side": MAX_SIDE}
    body = json.dumps(payload).encode("utf-8")
    endpoint = f"{url}/v1/measure"
    logger.info(
        "Depth engine request: %d frames, payload ~%.1f KB -> %s",
        len(encoded),
        len(body) / 1024.0,
        endpoint,
    )

    last_err = ""
    for attempt in range(1, 4):
        req = urllib.request.Request(endpoint, data=body, headers=_headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=_timeout()) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                if resp.status >= 400:
                    last_err = f"Depth engine HTTP {resp.status}: {raw[:300]}"
                    continue
                data = json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            last_err = f"Depth engine HTTP {exc.code}: {detail}"
            logger.warning("Depth engine attempt %d: %s", attempt, last_err)
            if exc.code in (502, 503, 504):
                time.sleep(1.5 * attempt)
                continue
            return False, {}, last_err
        except urllib.error.URLError as exc:
            last_err = (
                "GPU / tunnel unreachable. Re-run Kaggle bootstrap and update "
                f"DEPTH_ENGINE_URL. ({exc.reason})"
            )
            logger.warning("Depth engine attempt %d: %s", attempt, last_err)
            _last_health["ok"] = False
            _last_health["at"] = time.monotonic()
            _last_health["message"] = last_err
            time.sleep(1.0 * attempt)
            continue
        except TimeoutError:
            last_err = "Depth engine timed out — GPU may be cold-starting. Will use local fallback."
            logger.warning("Depth engine attempt %d timed out", attempt)
            time.sleep(1.0 * attempt)
            continue
        except Exception as exc:
            last_err = str(exc)
            logger.exception("Depth engine attempt %d failed", attempt)
            time.sleep(0.5 * attempt)
            continue

        if not isinstance(data, dict):
            return False, {}, "Depth engine returned non-object JSON"
        if data.get("success") is False:
            return False, {}, data.get("message") or data.get("error") or "Depth engine rejected the job"

        measurements = data.get("measurements")
        if not isinstance(measurements, dict) or not measurements:
            return False, {}, "Depth engine returned no measurements"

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

        _last_health["ok"] = True
        _last_health["at"] = time.monotonic()

        result = {
            "unit": data.get("unit") or "cm",
            "confidence": data.get("confidence") or "medium",
            "photos_used": data.get("photos_used") or len(encoded),
            "note": data.get("note")
            or "Measured by remote depth engine.",
            "measurements": normalised,
            "engine": "remote_depth",
            "depth_engine_url": url,
            "payload_frames": len(encoded),
        }
        if data.get("scale"):
            result["scale"] = data["scale"]
        return True, result, ""

    return False, {}, last_err or "Depth engine failed after retries"
