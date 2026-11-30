"""Fields and replay checks for a queued, client-captured pallet inspection."""
import hashlib
from datetime import datetime, timedelta

from core.sdk import PolicyDenied
from pydantic import AwareDatetime

from .schemas import Inspection, LoggerReading, Verdict

MAX_ATTEMPTS_PER_PALLET = 32


class QueuedInspection(Inspection):
    captured_at: AwareDatetime
    expected_verdict: Verdict
    logger: LoggerReading | None = None


def fingerprint(body):
    excluded = {"revision"}
    if body.evidence_source is None:
        excluded.add("evidence_source")
    return hashlib.sha256(body.model_dump_json(exclude=excluded).encode()).hexdigest()


def capture_time(body, session, now):
    captured = body.captured_at.astimezone(now.tzinfo)
    started = datetime.fromisoformat(session["started_at"])
    if not started - timedelta(minutes=5) <= captured <= now + timedelta(minutes=5):
        raise PolicyDenied("Capture time is outside the receiving session. Check the device clock.", 409)
    return captured


def attach_reading(pallet, reading, actor, at):
    if reading is None:
        return pallet
    payload = reading.model_dump()
    previous = pallet.get("logger_reading")
    if previous is not None:
        if any(previous[key] != value for key, value in payload.items()):
            raise PolicyDenied("The queued logger reading differs from the recorded reading.", 409)
        return pallet
    return {**pallet, "logger_reading": {**payload, "by": actor, "at": at}}
