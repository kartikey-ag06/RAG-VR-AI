"""Image metrics shared by Core capture clients and sector packs."""
import numpy as np
from PIL import Image


def compute_blur_score(img: Image.Image) -> float:
    """Grayscale, downscale longest side <= 512px, return 3x3 discrete Laplacian variance."""
    gray = img.convert("L")
    if max(gray.size) > 512:
        gray = gray.copy()
        gray.thumbnail((512, 512), Image.Resampling.BILINEAR)
    arr = np.asarray(gray, dtype=np.float64)
    if arr.shape[0] < 3 or arr.shape[1] < 3:
        return 0.0
    lap = (
        arr[:-2, 1:-1]
        + arr[2:, 1:-1]
        + arr[1:-1, :-2]
        + arr[1:-1, 2:]
        - 4.0 * arr[1:-1, 1:-1]
    )
    return float(np.var(lap))


def compute_dhash(img: Image.Image) -> int:
    """Convert to grayscale, resize to 9x8, and compute 64-bit horizontal difference hash."""
    resized = img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    h = 0
    for bit in diff.ravel():
        h = (h << 1) | int(bool(bit))
    return h


def hamming_distance(h1: int, h2: int) -> int:
    """Bitwise Hamming distance between two 64-bit hashes."""
    return (int(h1) ^ int(h2)).bit_count()
