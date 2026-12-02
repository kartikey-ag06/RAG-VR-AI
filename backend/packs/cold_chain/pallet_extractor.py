"""Barcode-first typed label reads. OCR suggestions require confirmation."""
import json
import re
from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Callable

import zxingcpp
from PIL import Image
from pydantic import ValidationError

from .schemas import ExtractedPalletData, normalize_gtin

LABEL_FIELDS = ("sku", "lot_number", "expiry_date", "temp_strip_state")
BARCODE_FIELDS = LABEL_FIELDS[:3]
AI = "(01|17|10)"
OCR_PROPOSAL_CEILING = .94


@dataclass(frozen=True)
class LabelRead:
    observations: ExtractedPalletData
    field_confidence: dict[str, float]
    barcode_gtin: str | None
    ocr_status: str


def parse_gs1(text: str) -> dict:
    """Read GTIN (01), expiry (17) and lot (10), respecting FNC1 separators."""
    text = re.sub(r"^\](?:C1|Q3)", "", text).strip()
    values = {}
    if text.startswith("("):
        parts = re.split(r"\(" + AI + r"\)", text)
        if parts[0] or len(parts) == 1 or any("(" in part or ")" in part for part in parts[2::2]):
            return {}
        tokens = zip(parts[1::2], parts[2::2])
    else:
        pairs = []
        while text:
            code, text = text[:2], text[2:]
            if code in ("01", "17"):
                size = 14 if code == "01" else 6
                value, text = text[:size], text[size:].lstrip("\x1d")
            elif code == "10":
                value, _, text = text.partition("\x1d")
            else:
                return {}
            pairs.append((code, value))
        tokens = pairs
    for code, value in tokens:
        if code in values or not value:
            return {}
        values[code] = value
    result = {}
    gtin = normalize_gtin(values.get("01", ""))
    if gtin is None or len(values["01"]) != 14:
        return {}
    result["gtin"] = gtin
    expiry = values.get("17")
    if expiry and re.fullmatch(r"[0-9]{6}", expiry):
        try:
            result["expiry_date"] = date(2000 + int(expiry[:2]), int(expiry[2:4]), int(expiry[4:]))
        except ValueError:
            pass
    lot = values.get("10")
    if lot and len(lot) <= 20 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./: -]*", lot):
        result["lot_number"] = lot
    return result


def read_barcode(image: Image.Image) -> dict:
    formats = (zxingcpp.BarcodeFormat.Code128, zxingcpp.BarcodeFormat.QRCode)
    records = []
    for scan in zxingcpp.read_barcodes(image, formats=formats, text_mode=zxingcpp.TextMode.Plain):
        text = scan.text
        if scan.symbology_identifier not in ("]C1", "]Q3") and not text.startswith("(01)"):
            continue
        decoded = parse_gs1(text)
        if decoded and decoded not in records:
            records.append(decoded)
    return records[0] if len(records) == 1 else {}


def _ocr_fields(raw: str) -> tuple[dict, dict]:
    try:
        cleaned = re.sub(r"\A\s*\x60{3}(?:json)?\s*|\s*\x60{3}\s*\Z", "", raw, flags=re.IGNORECASE)
        entries = json.loads(cleaned)
    except (ValueError, TypeError):
        return {}, {}
    if not isinstance(entries, dict):
        return {}, {}
    fields, scores = {}, {}
    for name in LABEL_FIELDS:
        entry = entries.get(name)
        if not isinstance(entry, dict) or type(entry.get("confidence")) not in (float, int):
            continue
        score = entry["confidence"]
        try:
            if not isfinite(score) or not 0 < score <= 1:
                continue
            validated = ExtractedPalletData.model_validate({name: entry.get("value"), "source": "CAMERA_OCR"})
        except (ValidationError, OverflowError):
            continue
        value = getattr(validated, name)
        if value is not None and value != "UNREADABLE":
            fields[name] = value
            scores[name] = min(float(score), OCR_PROPOSAL_CEILING)
    return fields, scores


def extract_label(image: Image.Image, *, expected_sku: str, expected_gtin: str | None,
                  ocr: Callable[[], str] | None = None,
                  rotated_ocr: Callable[[], str] | None = None) -> LabelRead:
    barcode = read_barcode(image)
    gtin = barcode.get("gtin")
    fields = {key: barcode[key] for key in BARCODE_FIELDS if key in barcode}
    known_gtin = expected_gtin or normalize_gtin(expected_sku)
    if known_gtin and gtin:
        fields["sku"] = expected_sku if gtin == known_gtin else gtin

    scores = dict.fromkeys(fields, 1.0)
    source = "CAMERA_BARCODE" if gtin else "CAMERA_OCR"
    ocr_status = "not_needed"
    if not all(key in fields for key in BARCODE_FIELDS):
        ocr_status = "unavailable"
        if ocr:
            try:
                suggestions, confidence = _ocr_fields(ocr())
            except RuntimeError:
                suggestions, confidence = {}, {}
            else:
                ocr_status = "no_read"
                if rotated_ocr and not any(key in suggestions for key in BARCODE_FIELDS):
                    try:
                        rotated, rotated_confidence = _ocr_fields(rotated_ocr())
                    except RuntimeError:
                        pass
                    else:
                        for key in BARCODE_FIELDS:
                            if key in rotated:
                                suggestions[key] = rotated[key]
                                confidence[key] = rotated_confidence[key]
            for key, value in suggestions.items():
                if key not in fields:
                    fields[key], scores[key] = value, confidence[key]
                    source, ocr_status = "CAMERA_OCR", "confirmation_required"

    confidence = min((scores.get(key, 0.0) for key in BARCODE_FIELDS), default=0.0)
    return LabelRead(ExtractedPalletData(**fields, source=source, ocr_confidence=confidence), scores, gtin, ocr_status)
