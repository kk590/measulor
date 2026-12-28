"""Photos or a short video -> sharp keyframes -> measurements.

Height is always estimated (never typed in).
Prefer remote depth engine (Kaggle + Cloudflare tunnel) when DEPTH_ENGINE_URL
is set; otherwise use local MediaPipe Pose world landmarks.
"""

import logging
from typing import Callable, List

from .config import Config
from .modules import depth_engine, keyframes, photo_measurements, photos

logger = logging.getLogger(__name__)

STAGES = ("photos", "pose", "measurements")


class PipelineError(RuntimeError):
    """User-facing pipeline failure."""


def run(photo_paths: List[str], work_dir: str, config: Config,
        on_stage: Callable[[str], None] = lambda stage: None) -> dict:
    del work_dir  # reserved for future artifact paths
    try:
        on_stage("photos")

        images = []
        used_video = False
        stills = [path for path in photo_paths if not keyframes.is_video(path)]
        clips = [path for path in photo_paths if keyframes.is_video(path)]
        if stills:
            images.extend(photos.load_images(stills))
        for clip in clips:
            used_video = True
            images.extend(keyframes.extract_video(clip))

        images, soft = keyframes.prune(images)
        if not images:
            raise PipelineError(
                "No usable frame. Hold the phone steady, full body, head to feet."
            )

        on_stage("pose")
        on_stage("measurements")

        result = None
        remote_err = ""
        prefer_remote = depth_engine.configured()
        # Config flag can force local-only for debugging
        force_local = getattr(config, "depth_engine_force_local", False)

        if prefer_remote and not force_local:
            ok, remote, remote_err = depth_engine.measure_images(images)
            if ok:
                result = remote
                logger.info("Measurements from remote depth engine")
            else:
                logger.warning("Remote depth engine failed (%s); falling back to local MediaPipe", remote_err)

        if result is None:
            result = photo_measurements.compute_from_photos(images)
            result = dict(result)
            result["engine"] = result.get("engine") or "local_mediapipe"
            if remote_err:
                result["remote_fallback"] = remote_err

        measured = (result.get("measurements") or {}).get("height")
        if not measured or not measured.get("value_cm"):
            raise PipelineError(
                "Could not estimate height from the photo. Use a clear full-body "
                "photo with head and feet visible, A-pose."
            )

        result = dict(result)
        if not result.get("scale"):
            result["scale"] = {
                "anchor": "pose",
                "known_cm": None,
                "pose_cm": round(float(measured["value_cm"]), 1),
                "factor": 1.0,
            }
        if not result.get("note"):
            result["note"] = (
                "Height estimated from pose (head to feet). "
                "Chest, waist and hip are derived from body widths. "
                "No points are tapped."
            )
        measurements = dict(result.get("measurements") or {})
        if "height" in measurements:
            measurements["height"] = {
                **measurements["height"],
                "method": measurements["height"].get("method") or "measured",
            }
        result["measurements"] = measurements
    except (photos.PhotoError, photo_measurements.MeasurementError) as exc:
        raise PipelineError(str(exc)) from exc
    except PipelineError:
        raise
    except Exception as exc:
        logger.exception("Pipeline crashed")
        raise PipelineError(str(exc).strip() or "Could not process the photos") from exc

    if soft:
        result["blur_warning"] = "Frames were soft. The sharpest one was kept."
    result["capture"] = {
        "keyframes": len(images),
        "video": used_video,
        "target_fps": 5 if used_video else None,
    }
    return {"photos": {"count": len(images)}, **result}
