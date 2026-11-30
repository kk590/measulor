"""Photos or a short video -> sharp keyframes -> height-locked measurements."""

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
        if height_cm is None:
            raise PipelineError("Enter the person's height in cm. That sets the scale.")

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
        result = lock(result, height_cm)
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
