"""Normalize photo evidence before storing it in the Core."""
import base64
import binascii
import warnings
from io import BytesIO

from PIL import Image, ImageOps

from .context import PolicyDenied


def normalize_evidence_jpeg(raw: str) -> bytes:
    try:
        data = base64.b64decode(raw, validate=True)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=["JPEG"]) as image:
                if not (image.width >= 160 and image.height >= 160 and image.width * image.height <= 4_000_000):
                    raise ValueError("Photo dimensions are outside the supported range")
                image = ImageOps.exif_transpose(image).convert("RGB")
                image.thumbnail((1280, 1280))
                output = BytesIO()
                image.save(output, "JPEG", quality=82)
                return output.getvalue()
    except (binascii.Error, ValueError, OSError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise PolicyDenied("Capture a valid JPEG of at least 160 × 160 pixels", 422) from exc
