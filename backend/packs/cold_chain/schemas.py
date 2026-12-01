"""Validated contracts for SOP-backed receiving decisions."""
from datetime import date
from enum import Enum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, model_validator

Code = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_./: -]*$")]
PalletId = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
StripPass = Literal["WHITE", "GREEN", "INTACT"]


def normalize_gtin(value: str) -> str | None:
    if len(value) not in (8, 12, 13, 14) or not value.isascii() or not value.isdecimal():
        return None
    total = sum(int(digit) * (3 if index % 2 == 0 else 1)
                for index, digit in enumerate(reversed(value[:-1])))
    return value.zfill(14) if (total + int(value[-1])) % 10 == 0 else None


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Rule(Payload):
    sku: Code
    source: str = Field(min_length=1, max_length=240)
    min_c: FiniteFloat = Field(ge=-100, le=50)
    max_c: FiniteFloat = Field(ge=-100, le=50)
    shelf_days: int = Field(ge=0, le=3650)
    expected_version: UUID | None = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.min_c > self.max_c:
            raise ValueError("Minimum temperature must be at or below the maximum")
        return self


class ReceivingSOPRule(Rule):
    product_name: str = Field(min_length=1, max_length=120)
    strip_pass_state: StripPass = "WHITE"
    assigned_bay: str = Field(min_length=1, max_length=32)
    quarantine_zone: str = Field(min_length=1, max_length=32)
    sop_clause_id: str = Field(min_length=1, max_length=80)
    sop_uid: str = Field(pattern=r"^[a-f0-9]{12}$")
    sop_page: int = Field(ge=1)
    sop_excerpt: str = Field(min_length=8, max_length=360)
    gtin: str | None = None

    @model_validator(mode="after")
    def validate_gtin(self):
        if self.gtin is not None:
            self.gtin = normalize_gtin(self.gtin)
            if self.gtin is None:
                raise ValueError("Enter a valid GTIN with its check digit")
        return self


class ExpectedPallet(Payload):
    pallet_id: PalletId
    sku: Code
    expected_lot: Code | None = None


class OrderImport(Payload):
    number: Code
    site: str = Field(min_length=1, max_length=120)
    csv_text: str | None = Field(default=None, min_length=1, max_length=80_000)
    pallets: list[ExpectedPallet] | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode="after")
    def exactly_one_manifest(self):
        if (self.csv_text is None) == (self.pallets is None):
            raise ValueError("Supply either CSV text or a JSON pallet list")
        return self


class ExtractedPalletData(Payload):
    sku: Code | None = None
    lot_number: Code | None = None
    expiry_date: date | None = None
    temp_strip_state: Literal["WHITE", "GREEN", "INTACT", "RED_BREACHED", "UNREADABLE"] | None = None
    ble_temp_c: FiniteFloat | None = Field(default=None, ge=-100, le=80, strict=True)
    ble_excursion: StrictBool = False
    manual_temp_c: FiniteFloat | None = Field(default=None, ge=-100, le=80, strict=True)
    ocr_confidence: FiniteFloat | None = Field(default=None, ge=0, le=1, strict=True)
    source: Literal["CAMERA_BARCODE", "CAMERA_OCR", "VOICE_FALLBACK", "BLE_HYBRID", "MANUAL_ENTRY"]


class Inspection(Payload):
    id: UUID
    session_id: UUID | None = None
    revision: int = Field(ge=0)
    lot: Code | None = None
    expires_on: date | None = None
    temperature_c: FiniteFloat | None = Field(default=None, ge=-100, le=80, strict=True)
    indicator: Literal["clear", "tripped", "unreadable"] | None = None
    observations: ExtractedPalletData | None = None
    evidence_source: Literal["PHONE_CAMERA", "GLASSES_COMPANION", "COMPANION_IMPORT"] | None = None
    jpeg: str = Field(min_length=1, max_length=700_000)
    note: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def one_observation_format(self):
        if self.observations is None and self.indicator is None:
            raise ValueError("Supply a temperature indicator or structured observations")
        if self.observations is not None and any(
            value is not None for value in (self.lot, self.expires_on, self.temperature_c, self.indicator)
        ):
            raise ValueError("Supply either the manual pilot fields or structured observations")
        return self


class CaptureFrame(Payload):
    id: UUID
    jpeg: str = Field(min_length=1, max_length=700_000)


class HeadsetFrame(CaptureFrame):
    session_id: UUID
    source: Literal["GLASSES_COMPANION"]
    signature: str = Field(min_length=1, max_length=128)


class HeadsetInspection(Payload):
    frame: HeadsetFrame
    revision: int = Field(ge=0)
    strip_state: Literal["WHITE", "GREEN", "INTACT", "RED_BREACHED", "UNREADABLE"]
    temperature_c: FiniteFloat | None = Field(default=None, ge=-100, le=80, strict=True)
    observations: ExtractedPalletData | None = None


class SessionStart(Payload):
    warehouse_zone: Literal["CHILLED_2_TO_8C", "SUBZERO_MINUS_20C"]
    capture_mode: Literal["WEB", "HEADSET"] = "WEB"


class LoggerReading(Payload):
    logger_id: Code
    max_recorded_c: FiniteFloat = Field(ge=-100, le=80, strict=True)
    excursion: StrictBool


class LoggerCapture(LoggerReading):
    session_id: UUID
    revision: int = Field(ge=0)


class Disposition(Payload):
    id: UUID
    revision: int = Field(ge=0)
    decision: Literal["release", "reject"]
    reason: str = Field(min_length=1, max_length=500)


class Verdict(str, Enum):
    PASS = "PASS"
    QUARANTINE = "QUARANTINE"
    RETRY_WIPE_OR_VOICE = "RETRY_WIPE_OR_VOICE"


class HeadsetQueuedInspection(Payload):
    frame: HeadsetFrame
    revision: int = Field(ge=0)
    captured_at: AwareDatetime
    expected_verdict: Verdict
    observations: ExtractedPalletData
    logger: LoggerReading | None = None


class VoiceTranscript(Payload):
    transcript: str = Field(min_length=1, max_length=1000)


class RuleVerificationResult(Payload):
    verdict: Verdict
    reasons: list[str]
    cited_sop_clause: str
    destination: str | None = None
