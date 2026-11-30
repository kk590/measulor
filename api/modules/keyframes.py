"""Pick sharp keyframes. Blurry frames from a shaky phone are dropped.

Stills are scored as-is. Video is sampled at about 5 frames per second
(inside the 3-8 fps band), then the same blur test is applied.
"""

from __future__ import annotations

from typing import List, Tuple

import cv2
import numpy as np

VIDEO_EXT = {".mp4", ".webm", ".mov", ".m4v"}
TARGET_FPS = 5
MAX_FRAMES = 16
MIN_LAPLACIAN = 45.0


def is_video(path: str) -> bool:
    lower = path.lower()
    return any(lower.endswith(ext) for ext in VIDEO_EXT)


def _variance(image: np.ndarray) -> float:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def extract_video(path: str) -> List[np.ndarray]:
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        return []
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if src_fps < 1:
        src_fps = 30.0
    step = max(1, int(round(src_fps / TARGET_FPS)))
    frames: List[np.ndarray] = []
    index = 0
    while len(frames) < MAX_FRAMES:
        ok, frame = cap.read()
        if not ok:
            break
        if index % step == 0 and frame is not None and frame.size:
            frames.append(frame)
        index += 1
    cap.release()
    return frames


def prune(images: List[np.ndarray]) -> Tuple[List[np.ndarray], bool]:
    """Return (kept, used_soft_fallback)."""
    scored = []
    for image in images:
        if image is None or getattr(image, "size", 0) == 0:
            continue
        scored.append((_variance(image), image))
    if not scored:
        return [], False
    sharp = [image for score, image in scored if score >= MIN_LAPLACIAN]
    if sharp:
        return sharp, False
    scored.sort(key=lambda item: item[0], reverse=True)
    return [scored[0][1]], True
