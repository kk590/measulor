"""Photos -> tailor measurements from MediaPipe world landmarks.

Linear sizes are joint-to-joint distances.
Circumference uses a circle: C = 2 * pi * r, where r is half the width
measured on this photo. Nothing is filled from a default height.
"""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

try:
    import mediapipe as mp
except ImportError:  # pragma: no cover
    mp = None

logger = logging.getLogger(__name__)

NOSE = 0
L_EAR, R_EAR = 7, 8
L_SHOULDER, R_SHOULDER = 11, 12
L_ELBOW, R_ELBOW = 13, 14
L_WRIST, R_WRIST = 15, 16
L_HIP, R_HIP = 23, 24
L_KNEE, R_KNEE = 25, 26
L_ANKLE, R_ANKLE = 27, 28
L_HEEL, R_HEEL = 29, 30
L_FOOT, R_FOOT = 31, 32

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

_pose_lock = threading.Lock()
_pose_instance = None
_pose_init_error: Optional[str] = None


class MeasurementError(ValueError):
    pass


@dataclass
class Measurement:
    value_cm: float
    method: str

    def to_dict(self) -> dict:
        return {"value_cm": round(float(self.value_cm), 1), "method": self.method}


def _dist(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.linalg.norm(a - b))


def _visibility(lm) -> float:
    try:
        v = getattr(lm, "visibility", None)
        return 1.0 if v is None else float(v)
    except Exception:
        return 1.0


def _xy(landmarks, index: int, width: int, height: int, min_vis: float = 0.25) -> Optional[np.ndarray]:
    try:
        lm = landmarks[index]
    except Exception:
        return None
    if _visibility(lm) < min_vis:
        return None
    try:
        return np.array([float(lm.x) * width, float(lm.y) * height], dtype=np.float64)
    except Exception:
        return None


def _world_xyz(world_landmarks, index: int, min_vis: float = 0.2) -> Optional[np.ndarray]:
    if world_landmarks is None:
        return None
    try:
        lm = world_landmarks[index]
    except Exception:
        return None
    if _visibility(lm) < min_vis:
        return None
    try:
        return np.array([float(lm.x), float(lm.y), float(lm.z)], dtype=np.float64)
    except Exception:
        return None


def _ensure_bgr_u8(image: np.ndarray) -> np.ndarray:
    if image is None or getattr(image, "size", 0) == 0:
        raise MeasurementError("Empty image")
    arr = np.asarray(image)
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    elif arr.ndim == 3 and arr.shape[2] == 4:
        arr = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
    elif arr.ndim != 3 or arr.shape[2] != 3:
        raise MeasurementError(f"Unsupported image shape {getattr(arr, 'shape', None)}")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if not arr.flags["C_CONTIGUOUS"]:
        arr = np.ascontiguousarray(arr)
    return arr


def _to_rgb_uint8(image: np.ndarray) -> np.ndarray:
    rgb = cv2.cvtColor(_ensure_bgr_u8(image), cv2.COLOR_BGR2RGB)
    if not rgb.flags["C_CONTIGUOUS"]:
        rgb = np.ascontiguousarray(rgb)
    return rgb


def _apply_gamma(bgr: np.ndarray, gamma: float) -> np.ndarray:
    inv = 1.0 / max(gamma, 0.05)
    table = np.array([((i / 255.0) ** inv) * 255 for i in range(256)]).astype("uint8")
    return cv2.LUT(bgr, table)


def _apply_clahe_lab(bgr: np.ndarray, clip: float = 2.5) -> np.ndarray:
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8)).apply(l)
    return cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)


def _enhance_variants(bgr: np.ndarray) -> List[Tuple[str, np.ndarray]]:
    variants: List[Tuple[str, np.ndarray]] = [("original", bgr)]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    mean = float(np.mean(gray))
    std = float(np.std(gray))
    if mean < 95:
        variants.append(("gamma_bright", _apply_gamma(bgr, 0.65)))
        variants.append(("clahe_dim", _apply_clahe_lab(bgr, clip=3.0)))
    elif mean > 185:
        variants.append(("gamma_dark", _apply_gamma(bgr, 1.35)))
        variants.append(("clahe_bright", _apply_clahe_lab(bgr, clip=2.0)))
    else:
        variants.append(("clahe", _apply_clahe_lab(bgr, clip=2.2)))
    if std < 40:
        variants.append(("clahe_strong", _apply_clahe_lab(bgr, clip=4.0)))
    seen, out = set(), []
    for name, img in variants:
        if name in seen:
            continue
        seen.add(name)
        out.append((name, img))
        if len(out) >= 4:
            break
    return out


def _lighting_hint(bgr: np.ndarray) -> str:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    mean = float(np.mean(gray))
    if mean < 55:
        return "Photo looks very dark. Face the room lights"
    if mean > 200:
        return "Photo looks overexposed or backlit"
    return "Use a clear full-body photo, A-pose, head to feet visible"


def _get_pose():
    global _pose_instance, _pose_init_error
    if _pose_instance is not None:
        return _pose_instance
    if _pose_init_error is not None:
        raise MeasurementError(_pose_init_error)
    with _pose_lock:
        if _pose_instance is not None:
            return _pose_instance
        if _pose_init_error is not None:
            raise MeasurementError(_pose_init_error)
        if mp is None:
            _pose_init_error = "mediapipe is not installed on this server"
            raise MeasurementError(_pose_init_error)
        solutions = getattr(mp, "solutions", None)
        if solutions is None or not hasattr(solutions, "pose"):
            _pose_init_error = "MediaPipe Pose is unavailable on this server"
            raise MeasurementError(_pose_init_error)
        try:
            _pose_instance = solutions.pose.Pose(
                static_image_mode=True,
                model_complexity=1,
                enable_segmentation=False,
                min_detection_confidence=0.35,
                min_tracking_confidence=0.35,
            )
            _pose_instance.process(np.zeros((256, 192, 3), dtype=np.uint8))
        except Exception as exc:
            logger.exception("Failed to initialise MediaPipe Pose")
            _pose_init_error = f"Pose engine failed to start: {type(exc).__name__}: {exc}"
            _pose_instance = None
            raise MeasurementError(_pose_init_error) from exc
        return _pose_instance


def _pose_once(rgb: np.ndarray):
    pose = _get_pose()
    with _pose_lock:
        try:
            result = pose.process(rgb)
        except Exception:
            logger.exception("MediaPipe pose.process failed")
            global _pose_instance
            try:
                if _pose_instance is not None:
                    _pose_instance.close()
            except Exception:
                pass
            _pose_instance = None
            pose = _get_pose()
            result = pose.process(rgb)
    if not result or not getattr(result, "pose_landmarks", None):
        return None, None
    world = None
    if getattr(result, "pose_world_landmarks", None):
        world = result.pose_world_landmarks.landmark
    return result.pose_landmarks.landmark, world


def _pose(image: np.ndarray):
    bgr = _ensure_bgr_u8(image)
    last_exc: Optional[Exception] = None
    for name, variant in _enhance_variants(bgr):
        try:
            landmarks, world = _pose_once(_to_rgb_uint8(variant))
            if landmarks is not None and world is not None:
                return landmarks, world
        except MeasurementError as exc:
            last_exc = exc
        except Exception as exc:
            last_exc = exc
            logger.warning("Enhancement %s failed: %s", name, exc)
    if isinstance(last_exc, MeasurementError):
        raise last_exc
    return None, None


def _segment_cm(world_lm, i: int, j: int) -> Optional[float]:
    a, b = _world_xyz(world_lm, i), _world_xyz(world_lm, j)
    if a is None or b is None:
        return None
    cm = _dist(a, b) * 100.0
    if cm <= 0 or cm > 250:
        return None
    return cm


def _mean_segments(world_lm, pairs) -> Optional[float]:
    vals = [cm for i, j in pairs if (cm := _segment_cm(world_lm, i, j)) is not None]
    if not vals:
        return None
    return float(np.mean(vals))


def _path_cm(world_lm, idxs) -> Optional[float]:
    total = 0.0
    for a, b in zip(idxs, idxs[1:]):
        seg = _segment_cm(world_lm, a, b)
        if seg is None:
            return None
        total += seg
    return total


def _keep(name: str, cm: Optional[float], out: Dict[str, Measurement]) -> None:
    if cm is None:
        return
    lo, hi = _BOUNDS[name]
    if lo <= cm <= hi:
        out[name] = Measurement(cm, "measured")


def _circumference(diameter_cm: Optional[float]) -> Optional[float]:
    """C = 2 * pi * r, with r = diameter / 2. Diameter is a width from this photo."""
    if diameter_cm is None or diameter_cm <= 0:
        return None
    radius = diameter_cm / 2.0
    return 2.0 * math.pi * radius


def _waist_width_cm(world_lm) -> Optional[float]:
    """Width where the torso narrows, between shoulder and hip on this skeleton."""
    sides = []
    for sh, hip in ((L_SHOULDER, L_HIP), (R_SHOULDER, R_HIP)):
        a, b = _world_xyz(world_lm, sh), _world_xyz(world_lm, hip)
        if a is None or b is None:
            return None
        sides.append(a + 0.62 * (b - a))
    cm = _dist(sides[0], sides[1]) * 100.0
    if cm <= 0 or cm > 80:
        return None
    return cm


def _height_cm(world_lm) -> Optional[float]:
    head, feet = [], []
    for idx in (NOSE, L_EAR, R_EAR):
        p = _world_xyz(world_lm, idx)
        if p is not None:
            head.append(p[1])
    for idx in (L_HEEL, R_HEEL, L_FOOT, R_FOOT, L_ANKLE, R_ANKLE):
        p = _world_xyz(world_lm, idx)
        if p is not None:
            feet.append(p[1])
    if not head or not feet:
        return None
    return abs(max(head) - min(feet)) * 100.0 + 8.0


def _measure_from_landmarks(lm, world_lm, w: int, h: int) -> Optional[Dict[str, Measurement]]:
    del lm, w, h
    if world_lm is None:
        return None
    results: Dict[str, Measurement] = {}
    shoulder = _segment_cm(world_lm, L_SHOULDER, R_SHOULDER)
    hip = _segment_cm(world_lm, L_HIP, R_HIP)
    waist_w = _waist_width_cm(world_lm)
    _keep("height", _height_cm(world_lm), results)
    _keep("shoulder_width", shoulder, results)
    _keep("hip_width", hip, results)
    _keep("chest_circumference", _circumference(shoulder), results)
    _keep("waist_circumference", _circumference(waist_w), results)
    _keep("hip_circumference", _circumference(hip), results)
    _keep("arm_length", _mean_segments(world_lm, ((L_SHOULDER, L_WRIST), (R_SHOULDER, R_WRIST))), results)
    _keep("torso_length", _mean_segments(world_lm, ((L_SHOULDER, L_HIP), (R_SHOULDER, R_HIP))), results)
    _keep("inseam", _mean_segments(world_lm, ((L_HIP, L_ANKLE), (R_HIP, R_ANKLE))), results)
    legs = [p for p in (
        _path_cm(world_lm, (L_HIP, L_KNEE, L_ANKLE)),
        _path_cm(world_lm, (R_HIP, R_KNEE, R_ANKLE)),
    ) if p is not None]
    _keep("leg_length", float(np.mean(legs)) if legs else None, results)
    if "shoulder_width" not in results or "hip_width" not in results:
        return None
    if "chest_circumference" not in results and "hip_circumference" not in results:
        return None
    return results


def compute_from_photos(images: List[np.ndarray]) -> dict:
    if not images:
        raise MeasurementError("No photo was provided. Nothing was estimated.")
    _get_pose()
    best: Optional[Tuple[int, Dict[str, Measurement]]] = None
    last_error: Optional[str] = None
    lighting_tip: Optional[str] = None
    for i, image in enumerate(images):
        try:
            if image is None or getattr(image, "size", 0) == 0:
                last_error = f"Photo {i + 1} is empty"
                continue
            bgr = _ensure_bgr_u8(image)
            lighting_tip = _lighting_hint(bgr)
            h, w = bgr.shape[:2]
            landmarks, world = _pose(bgr)
            if landmarks is None or world is None:
                last_error = "No full body detected in the photo"
                continue
            measured = _measure_from_landmarks(landmarks, world, w, h)
            if measured is None:
                last_error = "The photo does not show enough of the body to measure"
                continue
            if best is None or len(measured) > best[0]:
                best = (len(measured), measured)
        except MeasurementError as exc:
            last_error = str(exc).rstrip(".")
            logger.warning("Photo %d: %s", i, exc)
        except Exception:
            logger.exception("Unexpected failure on photo %d", i)
            last_error = "Could not read this photo"
    if best is None:
        detail = (last_error or "No measurements could be taken from the photo").rstrip(".")
        tip = lighting_tip or "Use one clear full-body photo, A-pose, head to feet visible"
        raise MeasurementError(f"{detail}. {tip}.")
    count, results = best
    return {
        "unit": "cm",
        "confidence": "high" if count >= 8 else "medium",
        "photos_used": len(images),
        "note": "Circumference = 2πr, r = half the width measured on this photo.",
        "measurements": {name: m.to_dict() for name, m in results.items()},
    }
