"""Depth cloud and tape-style slices. NumPy only. No Open3D, no PyTorch."""

from __future__ import annotations

import math
import os
from typing import Optional

import cv2
import numpy as np

try:
    import ctypes
except ImportError:  # pragma: no cover
    ctypes = None


def pixels_per_cm(frame: np.ndarray, height_cm: float) -> tuple[float, str]:
    """A4 is 21 cm wide. ArUco or a paper-shaped contour beats the height guess."""
    h, w = frame.shape[:2]
    if hasattr(cv2, "aruco"):
        try:
            dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
            params = cv2.aruco.DetectorParameters()
            detector = cv2.aruco.ArucoDetector(dictionary, params)
            _corners, ids, _rej = detector.detectMarkers(frame)
            if ids is not None and len(_corners):
                pts = _corners[0].reshape(-1, 2)
                side = float(np.linalg.norm(pts[0] - pts[1]))
                if side > 20:
                    return side / 5.0, "aruco"
        except Exception:
            pass
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 60, 160)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < 2500:
            continue
        approx = cv2.approxPolyDP(cnt, 0.04 * cv2.arcLength(cnt, True), True)
        if len(approx) != 4:
            continue
        _x, _y, bw, bh = cv2.boundingRect(approx)
        short, long = sorted((bw, bh))
        if short < 40:
            continue
        ratio = long / float(short)
        if 1.25 <= ratio <= 1.55 and (best is None or area > best[0]):
            best = (area, float(short))
    if best:
        return best[1] / 21.0, "a4"
    person_px = h * 0.85
    return person_px / float(height_cm), "height"


class DepthEngine:
    def __init__(self):
        self.mode = "none"
        self.lib = None
        self.ctx = None
        self._try_cpp()

    def _try_cpp(self) -> None:
        if ctypes is None:
            return
        lib_path = os.environ.get("DEPTH_LIB", "/app/libdepthanything.so")
        model = os.environ.get("DEPTH_MODEL", "/app/model.gguf")
        if not (os.path.isfile(lib_path) and os.path.isfile(model) and os.path.getsize(model) > 1_000_000):
            return
        try:
            lib = ctypes.CDLL(lib_path)
            lib.da_capi_load.argtypes = [ctypes.c_char_p, ctypes.c_int]
            lib.da_capi_load.restype = ctypes.c_void_p
            lib.da_capi_depth_dense.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
                ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
                ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
                ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
                ctypes.POINTER(ctypes.c_int),
            ]
            lib.da_capi_depth_dense.restype = ctypes.c_int
            lib.da_capi_free_floats.argtypes = [ctypes.POINTER(ctypes.c_float)]
            ctx = lib.da_capi_load(model.encode(), 2)
            if not ctx:
                return
            self.lib = lib
            self.ctx = ctx
            self.mode = "cpp"
        except Exception:
            self.mode = "none"

    def depth(self, image_path: str, shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
        """Return depth HxW and 3x3 intrinsics."""
        h, w = shape
        intr = np.array([[0.9 * w, 0, w / 2], [0, 0.9 * w, h / 2], [0, 0, 1]], dtype=np.float32)
        if self.mode != "cpp":
            return self._relative_depth(image_path, shape), intr
        hh, ww = ctypes.c_int(), ctypes.c_int()
        depth_p = ctypes.POINTER(ctypes.c_float)()
        conf_p = ctypes.POINTER(ctypes.c_float)()
        sky_p = ctypes.POINTER(ctypes.c_float)()
        ext = (ctypes.c_float * 12)()
        inn = (ctypes.c_float * 9)()
        metric = ctypes.c_int()
        rc = self.lib.da_capi_depth_dense(
            self.ctx, image_path.encode(), ctypes.byref(hh), ctypes.byref(ww),
            ctypes.byref(depth_p), ctypes.byref(conf_p), ctypes.byref(sky_p),
            ext, inn, ctypes.byref(metric),
        )
        if rc != 0 or not depth_p:
            return self._relative_depth(image_path, shape), intr
        arr = np.ctypeslib.as_array(depth_p, shape=(hh.value * ww.value,)).copy()
        self.lib.da_capi_free_floats(depth_p)
        if conf_p:
            self.lib.da_capi_free_floats(conf_p)
        if sky_p:
            self.lib.da_capi_free_floats(sky_p)
        depth = arr.reshape(hh.value, ww.value)
        fx, fy, cx, cy = float(inn[0]), float(inn[4]), float(inn[2]), float(inn[5])
        if fx > 1 and fy > 1:
            intr = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], dtype=np.float32)
        return depth.astype(np.float32), intr

    def _relative_depth(self, image_path: str, shape: tuple[int, int]) -> np.ndarray:
        """Cheap stand-in when the 99 MB model is not on disk. Not metric."""
        image = cv2.imread(image_path, cv2.IMREAD_GRAYSCALE)
        if image is None:
            h, w = shape
            return np.ones((h, w), dtype=np.float32)
        small = cv2.resize(image, (160, 160))
        blur = cv2.GaussianBlur(small, (0, 0), 8)
        # Darker, sharper foreground reads as nearer. Relative units only.
        near = cv2.resize(blur.astype(np.float32), (shape[1], shape[0]))
        near = (near.max() - near) + 1.0
        return near


def xyz_from_depth(depth: np.ndarray, intr: np.ndarray) -> np.ndarray:
    h, w = depth.shape
    v, u = np.mgrid[0:h, 0:w]
    z = depth.astype(np.float32)
    valid = np.isfinite(z) & (z > 1e-4)
    fx, fy, cx, cy = float(intr[0, 0]), float(intr[1, 1]), float(intr[0, 2]), float(intr[1, 2])
    x = (u - cx) * z / max(fx, 1e-3)
    y = (v - cy) * z / max(fy, 1e-3)
    pts = np.stack([x, -y, z], axis=-1)  # Y up
    pts = pts[valid]
    if len(pts) > 50000:
        pts = pts[:: len(pts) // 50000]
    return pts.astype(np.float32)


def keep_person(pts: np.ndarray) -> np.ndarray:
    if len(pts) < 30:
        return pts
    z = pts[:, 2]
    med = np.median(z)
    pts = pts[z < med + 0.5]
    center = np.median(pts, axis=0)
    dist = np.linalg.norm(pts - center, axis=1)
    mad = np.median(np.abs(dist - np.median(dist))) + 1e-6
    pts = pts[dist < np.percentile(dist, 95)]
    pts = pts[dist < (np.median(dist) + 4 * mad)]
    return pts


def scale_to_cm(pts: np.ndarray, height_cm: float, ppc: float, source: str) -> tuple[np.ndarray, dict]:
    if len(pts) < 10:
        raise RuntimeError("Point cloud is empty")
    span = float(pts[:, 1].max() - pts[:, 1].min())
    if span < 1e-4:
        raise RuntimeError("Point cloud has no height")
    factor = float(height_cm) / span
    cloud = pts * factor
    info = {"scale_source": source, "pixels_per_cm": round(ppc, 3), "factor": round(factor, 4)}
    measured = float(cloud[:, 1].max() - cloud[:, 1].min())
    if abs(measured - height_cm) > 5:
        cloud *= float(height_cm) / measured
        info["rescaled"] = True
    return cloud, info


def _ellipse(xz: np.ndarray) -> Optional[float]:
    if len(xz) < 20:
        return None
    x = xz - xz.mean(axis=0)
    cov = np.cov(x.T)
    vals = np.clip(np.linalg.eigvalsh(cov), 1e-8, None)
    a = math.sqrt(2.0 * float(vals[-1]))
    b = math.sqrt(2.0 * float(vals[0]))
    if a < 2 or b < 2:
        return None
    circ = math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b)))
    if circ < 30 or circ > 200:
        return None
    return float(circ)


def measure_slice(cloud: np.ndarray, y: float, tol: float = 1.0) -> Optional[float]:
    slab = cloud[np.abs(cloud[:, 1] - y) <= tol]
    if len(slab) < 20:
        slab = cloud[np.abs(cloud[:, 1] - y) <= 3.0]
    return _ellipse(slab[:, [0, 2]])


def narrowest(cloud: np.ndarray, y: float) -> Optional[float]:
    best = None
    step = y - 5
    while step <= y + 5:
        value = measure_slice(cloud, step)
        if value is not None and (best is None or value < best):
            best = value
        step += 1
    return best


def levels(cloud: np.ndarray, gender: str) -> dict:
    y0, y1 = float(cloud[:, 1].min()), float(cloud[:, 1].max())
    span = y1 - y0
    shoulder = y0 + span * 0.82
    drop = 10.0 if gender == "female" else 12.0
    hip = y0 + span * 0.48
    return {
        "neck": shoulder + 6.0,
        "shoulder": shoulder,
        "chest": shoulder - drop,
        "waist": hip + 10.0,
        "hip": hip,
        "ankle": y0 + span * 0.05,
    }


def measure_cloud(cloud: np.ndarray, gender: str, cloth: str, body: str) -> dict:
    lv = levels(cloud, gender)
    cloth = cloth.lower()
    if cloth in {"blouse", "sherwani"}:
        lv["chest"] -= 2.0
    raw = {
        "chest": measure_slice(cloud, lv["chest"]),
        "waist": narrowest(cloud, lv["waist"]),
        "hip": measure_slice(cloud, lv["hip"]),
        "neck": measure_slice(cloud, lv["neck"]),
        "shoulder": None,
        "sleeve": None,
        "pant_length": round(lv["hip"] - lv["ankle"], 1),
    }
    # Shoulder width is the X span of the shoulder slice, not a girth.
    band = cloud[np.abs(cloud[:, 1] - lv["shoulder"]) <= 3]
    if len(band) >= 10:
        raw["shoulder"] = round(float(np.percentile(band[:, 0], 95) - np.percentile(band[:, 0], 5)), 1)
    if raw["neck"] is not None:
        raw["neck"] = raw["neck"] * 0.9
    off = 1.0 if cloth in {"blouse", "sherwani", "suit"} else 2.0
    if body.lower() == "heavy":
        off += 1.0
    final = {}
    for key, value in raw.items():
        if value is None:
            final[key] = None
            continue
        raw[key] = round(float(value), 1)
        final[key] = round(float(value) - off, 1) if key in {"chest", "waist", "hip", "neck"} else raw[key]
    return {"raw": raw, "final": final}


def height_formula(height_cm: float, cloth: str, body: str) -> dict:
    h = float(height_cm)
    shoulder = h * 0.25
    chest = shoulder * 2.8 - 4.0
    raw = {
        "chest": round(chest, 1),
        "waist": round(chest * 0.86, 1),
        "hip": round(chest * 0.98, 1),
        "neck": round(h * 0.21, 1),
        "shoulder": round(shoulder, 1),
        "sleeve": round(h * 0.36, 1),
        "pant_length": round(h * 0.45, 1),
    }
    off = 1.0 if cloth.lower() in {"blouse", "sherwani", "suit"} else 2.0
    if body.lower() == "heavy":
        off += 1.0
    final = {k: round(v - off, 1) if k in {"chest", "waist", "hip", "neck"} else v for k, v in raw.items()}
    return {"raw": raw, "final": final}
