"""Verify that a frame reached Core through an enrolled receiving adapter."""
import base64
import hashlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from core.sdk import PolicyDenied

HEADSET_MODE = "HEADSET"
WEB_MODE = "WEB"


def receiving_mode(order):
    return (order.get("receiving_session") or {}).get("capture_mode", WEB_MODE)


def enrolled_key(ctx, request):
    encoded = ctx.config.get(request, "headset_public_key")
    if not encoded:
        raise PolicyDenied("Enroll the Meta receiving adapter in Admin Centre first.", 409)
    try:
        der = base64.b64decode(encoded, validate=True)
        key = serialization.load_der_public_key(der)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError("Expected a P-256 public key")
    except ValueError as exc:
        raise PolicyDenied("The enrolled receiving adapter key is invalid.", 409) from exc
    return key, hashlib.sha256(der).hexdigest()


def verify_headset_frame(ctx, request, order_id, pallet_id, frame):
    key, device = enrolled_key(ctx, request)
    digest = hashlib.sha256(frame.jpeg.encode("utf-8")).hexdigest()
    message = "\n".join(("cold-chain:headset-frame:v1", str(order_id), str(frame.session_id),
                         pallet_id, str(frame.id), digest)).encode()
    try:
        key.verify(base64.b64decode(frame.signature, validate=True), message, ec.ECDSA(hashes.SHA256()))
    except (ValueError, InvalidSignature) as exc:
        raise PolicyDenied("The frame was not signed by the enrolled Meta receiving adapter.", 403) from exc
    return device, digest
