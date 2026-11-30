"""Local quality checks for label captures before any extraction."""
from dataclasses import asdict, dataclass

import numpy as np
from PIL import Image

from core.sdk.capture import compute_blur_score, compute_dhash, hamming_distance


@dataclass(frozen=True)
class FrameQuality:
    dhash: str
    blur_score: float
    glare_fraction: float
    brightness: float
    reason: str | None = None

    def to_dict(self):
        return asdict(self) | {"accepted": self.reason is None, "suggest_torch": self.reason == "low_light"}


def assess_frame(image: Image.Image, *, previous_hash: str | None = None, blur_floor: float = 60) -> FrameQuality:
    width, height = image.size
    gray = image.convert("L")
    gray.thumbnail((512, 512), Image.Resampling.BILINEAR)
    w, h = gray.size
    region = np.asarray(gray.crop((w // 5, h // 5, w - w // 5, h - h // 5)))
    brightness = float(region.mean())
    glare = float(np.count_nonzero(region >= 250) / region.size)
    blur = compute_blur_score(gray)
    digest = compute_dhash(gray)
    reason = None
    if min(width, height) < 240:
        reason = "too_small"
    elif brightness < 45:
        reason = "low_light"
    elif glare > .18:
        reason = "glare"
    elif blur < blur_floor:
        reason = "blur"
    elif previous_hash is not None and hamming_distance(digest, int(previous_hash, 16)) < 5:
        reason = "duplicate"
    return FrameQuality(f"{digest:016x}", round(blur, 2), round(glare, 4), round(brightness, 1), reason)
