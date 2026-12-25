"""Depth cloud and tape-style slices. NumPy only. No Open3D, no PyTorch.

Height is estimated from MediaPipe Pose when available (no manual height input).
"""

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

try:
    import mediapipe as mp
except ImportError:  # pragma: no cover
    mp = None

_pose = None


def estimate_height_cm(frame: np.ndarray) -> Optional[float]:
    """Head-to-feet height from MediaPipe Pose world landmarks (cm)."""
    global _pose
    if mp is None or frame is None or getattr(frame, "size", 0) == 0:
        return None
    try:
        if _pose is None:
            _pose = mp.solutions.pose.Pose(
                static_image_mode=True,
                model_complexity=1,
                enable_segmentation=False,
                min_detection_confidence=0.4,
            )
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        result = _pose.process(rgb)
        if not result or not result.pose_world_landmarks:
            return None
        lm = result.pose_world_landmarks.landmark
        head_y = []
        foot_y = []
        for idx in (0, 7, 8):  # nose, ears
            try:
                p = lm[idx]
                if getattr(p, "visibility", 1.0) >= 0.2:
                    head_y.append(float(p.y))
            except Exception:
                pass
        for idx in (27, 28, 29, 30, 31, 32):  # ankles, heels, feet
            try:
                p = lm[idx]
                if getattr(p, "visibility", 1.0) >= 0.2:
                    foot_y.append(float(p.y))
            except Exception:
                pass
        if not head_y or not foot_y:
            return None
        # World Y: more negative is often higher; take absolute span + head offset
        cm = abs(max(head_y) - min(foot_y)) * 100.0 + 8.0
        if 120.0 <= cm <= 220.0:
            return round(cm, 1)
        return None
    except Exception:
        return None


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
    """Depth Anything V2 Small (ONNX) or depth-anything.cpp. No fake depth."""

    def __init__(self):
        self.mode = "none"
        self.lib = None
        self.ctx = None
        self.session = None
        self.input_name = ""
        self._try_cpp()
        if self.mode == "none":
            self._try_onnx()

    def _try_onnx(self) -> None:
        path = os.environ.get("DEPTH_ONNX", "/app/depth.onnx")
        if not (os.path.isfile(path) and os.path.getsize(path) > 1_000_000):
            return
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            opts.inter_op_num_threads = 1
            self.session = ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])
            self.input_name = self.session.get_inputs()[0].name
            self.mode = "onnx"
        except Exception:
            self.mode = "none"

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
        if self.mode == "onnx":
            return self._onnx_depth(image_path, shape)
        if self.mode != "cpp":
            raise RuntimeError("Depth model is not loaded")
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
            raise RuntimeError("Depth model returned no depth")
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

    def _onnx_depth(self, image_path: str, shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
        """Depth Anything V2. Larger network output means closer, so Z is inverted."""
        bgr = cv2.imread(image_path, cv2.IMREAD_COLOR)
        if bgr is None:
            raise RuntimeError("Could not read a frame for the depth model")
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        rgb = cv2.resize(rgb, (518, 518), interpolation=cv2.INTER_CUBIC)
        x = rgb.astype(np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        x = (x - mean) / std
        x = np.transpose(x, (2, 0, 1))[None, ...]
        out = self.session.run(None, {self.input_name: x})[0]
        pred = np.squeeze(out).astype(np.float32)
        pred = pred - float(np.min(pred))
        pred = pred / (float(np.max(pred)) + 1e-6)
        z = 1.0 / (pred + 0.2)
        h, w = shape
        z = cv2.resize(z, (w, h))
        intr = np.array([[0.9 * w, 0, w / 2], [0, 0.9 * w, h / 2], [0, 0, 1]], dtype=np.float32)
        return z.astype(np.float32), intr


def body_mesh(depth: np.ndarray, intr: np.ndarray, step: int = 6) -> tuple[np.ndarray, int]:
    """Triangle mesh of the nearer body. Returns vertices and a face count."""
    small = depth[::step, ::step]
    h, w = small.shape
    if h < 4 or w < 4:
        return np.zeros((0, 3), np.float32), 0
    cut = float(np.percentile(small, 55))
    mask = small <= cut
    fx, fy = float(intr[0, 0]) / step, float(intr[1, 1]) / step
    cx, cy = float(intr[0, 2]) / step, float(intr[1, 2]) / step
    idx = -np.ones((h, w), dtype=np.int32)
    verts = []
    for v in range(h):
        for u in range(w):
            if not mask[v, u]:
                continue
            z = float(small[v, u])
            if not math.isfinite(z) or z <= 1e-4:
                continue
            idx[v, u] = len(verts)
            verts.append(((u - cx) * z / max(fx, 1e-3), -((v - cy) * z / max(fy, 1e-3)), z))
    faces = 0
    for v in range(h - 1):
        for u in range(w - 1):
            a, b = idx[v, u], idx[v, u + 1]
            c, d = idx[v + 1, u], idx[v + 1, u + 1]
            if min(a, b, c, d) < 0:
                continue
            faces += 2
    if not verts:
        return np.zeros((0, 3), np.float32), 0
    return np.asarray(verts, dtype=np.float32), faces


def spin_cloud(pts: np.ndarray, index: int, count: int) -> np.ndarray:
    """Place each frame of a 360 turn around the body. Y is up."""
    if count <= 1 or len(pts) == 0:
        return pts
    ang = 2.0 * math.pi * index / count
    c, s = math.cos(ang), math.sin(ang)
    out = pts.copy()
    x, z = pts[:, 0], pts[:, 2]
    out[:, 0] = c * x + s * z
    out[:, 2] = -s * x + c * z
    return out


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
