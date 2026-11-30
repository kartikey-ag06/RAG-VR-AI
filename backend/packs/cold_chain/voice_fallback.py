"""Propose observed label fields from a short, operator-initiated transcript."""
import re
from datetime import date, datetime

from .schemas import ExtractedPalletData

AUDIO_FORMATS = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "mp4",
                 "audio/wav": "wav", "audio/x-wav": "wav"}
MAX_AUDIO_BYTES = 750_000
LABEL = re.compile(r"(?<![\w./:-])(sku|lot(?: number)?|expir(?:y|ation)(?: date)?|(?:temperature )?strip)(?=[\s:=])\s*[:=]?\s*", re.I)
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,79}")


def expiry_date(text):
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text, flags=re.I)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    if not re.search(r"\b\d{4}$", text):
        return None
    text = text.replace(",", "")
    for fmt in ("%B %d %Y", "%d %B %Y", "%b %d %Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_transcript(transcript):
    matches = list(LABEL.finditer(transcript))
    items = {}
    for i, match in enumerate(matches):
        key = match[1].lower()
        field = ("sku" if key == "sku" else "lot_number" if key.startswith("lot") else
                 "expiry_date" if key.startswith("expir") else "temp_strip_state")
        end = matches[i + 1].start() if i + 1 < len(matches) else len(transcript)
        value = transcript[match.end():end].strip(" ,.;\t\n")
        if field in items:
            items[field] = None
        elif field == "expiry_date":
            items[field] = expiry_date(value)
        elif field == "temp_strip_state":
            items[field] = {"white": "WHITE", "green": "GREEN", "intact": "INTACT",
                            "red": "RED_BREACHED", "red breached": "RED_BREACHED"}.get(value.lower())
        else:
            items[field] = value.upper() if CODE.fullmatch(value) else None
    return ExtractedPalletData(source="VOICE_FALLBACK", **items)
