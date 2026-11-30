"""RunPod serverless handler. ROMP runs only when this image is on a GPU.

Returns an error dict (not a crash) when the checkpoint is missing so Render
can switch to the labeled fallback.
"""

from __future__ import annotations

import base64
import os
import traceback

import cv2
import numpy as np

from measure import measure_body


def _decode_frames(payload: dict) -> list:
    frames = []
    for item in payload.get("frames") or []:
        raw = item.split(",", 1)[1] if isinstance(item, str) and "," in item else item
        arr = np.frombuffer(base64.b64decode(raw), dtype=np.uint8)
        image = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if image is not None:
            frames.append(image)
    return frames


def _a4_px(image: np.ndarray):
    """Return the pixel width of a paper-like quadrilateral, or None."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 60, 160)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < 2000:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.04 * peri, True)
        if len(approx) != 4:
            continue
        x, y, w, h = cv2.boundingRect(approx)
        short, long = sorted((w, h))
        if short < 40:
            continue
        ratio = long / float(short)
        if 1.25 <= ratio <= 1.55 and (best is None or area > best[0]):
            best = (area, float(short))
    return None if best is None else best[1]


def _body_px_height(image: np.ndarray) -> float:
    return float(image.shape[0]) * 0.85


def _load_romp():
    import romp  # type: ignore
    settings = romp.default_settings
    # Official checkpoint name. The image build downloads it; we do not vendor it.
    settings.model_path = os.environ.get("ROMP_CHECKPOINT", "rom-p.pth")
    settings.gpu = os.environ.get("ROMP_GPU", "0")
    settings.calc_smpl = True
    return romp.ROMP(settings)


def _average_beta_and_mesh(model, frames: list):
    betas = []
    last = None
    for frame in frames:
        output = model(frame)
        if output is None:
            continue
        last = output
        beta = getattr(output, "smpl_betas", None)
        if beta is None and isinstance(output, dict):
            beta = output.get("smpl_betas")
        if beta is not None:
            betas.append(np.asarray(beta, dtype=float).reshape(-1)[:10])
    if not betas or last is None:
        raise RuntimeError("ROMP found no person in the keyframes")
    beta = np.mean(np.stack(betas, axis=0), axis=0)
    # T-pose mesh from the averaged shape. Pose stays at zero.
    smpl = getattr(model, "smpl", None)
    if smpl is None:
        raise RuntimeError("ROMP did not expose an SMPL body. Cannot slice a mesh.")
    import torch
    beta_t = torch.tensor(beta, dtype=torch.float32).view(1, -1)
    pose = torch.zeros(1, 72)
    with torch.no_grad():
        out = smpl(betas=beta_t, body_pose=pose[:, 3:], global_orient=pose[:, :3])
    verts = out.vertices[0].detach().cpu().numpy()
    joints = out.joints[0, :24].detach().cpu().numpy()
    return verts, joints


def _scale_to_cm(verts, joints, height_cm: float, frames: list):
    head_y = float(joints[15, 1])  # SMPL head joint
    ankle_y = float(min(joints[7, 1], joints[8, 1]))
    mesh_h = abs(head_y - ankle_y)
    if mesh_h < 1e-4:
        raise RuntimeError("Mesh height is zero")
    height_scale = float(height_cm) / mesh_h
    a4 = _a4_px(frames[0]) if frames else None
    if a4:
        body_cm = _body_px_height(frames[0]) * (21.0 / a4)
        a4_scale = body_cm / mesh_h
        # Only trust the paper if it is in a sane range versus the typed height.
        if 0.7 * height_scale <= a4_scale <= 1.3 * height_scale:
            factor = (height_scale + a4_scale) / 2.0
        else:
            factor = height_scale
            a4 = None
    else:
        factor = height_scale
    return verts * factor, joints * factor, {"height_scale": height_scale, "a4_px": a4, "factor": factor}


def reconstruct(payload: dict) -> dict:
    frames = _decode_frames(payload)
    if len(frames) < 1:
        raise RuntimeError("No keyframes arrived")
    height_cm = float(payload.get("height_cm") or 0)
    if height_cm < 120 or height_cm > 220:
        raise RuntimeError("height_cm must be between 120 and 220")
    model = _load_romp()
    verts, joints = _average_beta_and_mesh(model, frames)
    verts, joints, scale = _scale_to_cm(verts, joints, height_cm, frames)
    measured = measure_body(
        verts, joints,
        gender=payload.get("gender") or "male",
        cloth_type=payload.get("cloth_type") or "shirt",
        body_type=payload.get("body_type") or "normal",
    )
    return {
        "ok": True,
        "measurements": measured,
        "scale": scale,
        "frames_used": len(frames),
        "model": "romp-smpl",
    }


def handler(job):
    try:
        payload = (job or {}).get("input") or {}
        return reconstruct(payload)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "trace": traceback.format_exc()[-1500:]}


if __name__ == "__main__":
    import runpod  # type: ignore
    runpod.serverless.start({"handler": handler})
