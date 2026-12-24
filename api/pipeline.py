"""Photos or a short video -> sharp keyframes -> measurements.

Height is estimated from MediaPipe Pose world landmarks when the user does not
enter a known height. If a known height is provided, measurements are locked
to that scale (tailor workflow).
"""

import logging
from typing import Callable, List, Optional

from .config import Config
from .modules import keyframes, photo_measurements, photos
from .modules.height_scale import ScaleError, lock

logger = logging.getLogger(__name__)

STAGES = ("photos", "pose", "measurements")


class PipelineError(RuntimeError):
    """User-facing pipeline failure."""


def run(photo_paths: List[str], work_dir: str, config: Config,
        on_stage: Callable[[str], None] = lambda stage: None,
        height_cm: Optional[float] = None) -> dict:
    del work_dir, config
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
        result = photo_measurements.compute_from_photos(images)

        if height_cm is not None:
            # Known height anchors the scale (classic tailor flow).
            result = lock(result, height_cm)
        else:
            # Automatic mode: keep MediaPipe-estimated height and relative sizes.
            measured = (result.get("measurements") or {}).get("height")
            if not measured or not measured.get("value_cm"):
                raise PipelineError(
                    "Could not estimate height from the photo. Use a clear full-body "
                    "photo with head and feet visible, A-pose."
                )
            result = dict(result)
            result["scale"] = {
                "anchor": "pose",
                "known_cm": None,
                "pose_cm": round(float(measured["value_cm"]), 1),
                "factor": 1.0,
            }
            result["note"] = (
                "Height estimated from MediaPipe Pose (head to feet). "
                "Chest, waist and hip are 2πr on the body widths from this photo. "
                "No height was entered; no points are tapped."
            )
            # Mark height method clearly for the UI.
            measurements = dict(result.get("measurements") or {})
            if "height" in measurements:
                measurements["height"] = {
                    **measurements["height"],
                    "method": "measured",
                }
            result["measurements"] = measurements
    except (photos.PhotoError, photo_measurements.MeasurementError, ScaleError) as exc:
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
