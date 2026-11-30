"""Phase 1 decision tests use synthetic readings and no external services."""
from datetime import date

import pytest

from packs.cold_chain.rule_verifier import verify
from packs.cold_chain.schemas import ExtractedPalletData, ReceivingSOPRule, Verdict


RULE = ReceivingSOPRule(
    sku="TEST17", source="Synthetic SOP", min_c=2, max_c=8, shelf_days=14,
    product_name="Test item", strip_pass_state="WHITE", assigned_bay="Test Bay 4",
    quarantine_zone="Test Q1", sop_clause_id="CC-17", sop_uid="abcdef123456",
    sop_page=1, sop_excerpt="CC-17 synthetic test policy.",
)
TODAY = date(2026, 11, 30)


def decision(**changes):
    fields = {
        "sku": "TEST17", "lot_number": "LOT17", "expiry_date": date(2027, 1, 1),
        "temp_strip_state": "WHITE", "ocr_confidence": .95, "source": "CAMERA_OCR",
    }
    return verify(ExtractedPalletData(**(fields | changes)), RULE, expected_sku="TEST17",
                  expected_lot="LOT17", received_on=TODAY)


def test_pass_returns_assigned_bay_and_clause():
    result = decision(ble_temp_c=8)
    assert result.verdict == Verdict.PASS
    assert result.destination == "Test Bay 4"
    assert result.cited_sop_clause == "CC-17"


@pytest.mark.parametrize(("changes", "reason"), [
    ({"expiry_date": date(2026, 11, 29)}, "shelf life"),
    ({"temp_strip_state": "RED_BREACHED"}, "Temperature excursion"),
    ({"ble_temp_c": 8.1, "manual_temp_c": 5}, "Temperature excursion"),
    ({"sku": "WRONG"}, "SKU differs"),
    ({"lot_number": "WRONG"}, "Lot differs"),
])
def test_quarantine_cites_clauses(changes, reason):
    result = decision(**changes)
    assert result.verdict == Verdict.QUARANTINE
    assert reason in result.reasons[0]
    assert result.cited_sop_clause == "CC-17"
    assert result.destination == "Test Q1"


@pytest.mark.parametrize("changes", [
    {"ocr_confidence": .949999, "ble_temp_c": 12},
    {"ocr_confidence": None},
    {"expiry_date": None},
    {"source": "VOICE_FALLBACK", "lot_number": None},
    {"temp_strip_state": "UNREADABLE"},
    {"temp_strip_state": "GREEN"},
    {"sku": None},
])
def test_unverified_observations_request_retry(changes):
    result = decision(**changes)
    assert result.verdict == Verdict.RETRY_WIPE_OR_VOICE
    assert result.destination is None


def test_voice_fallback_does_not_require_ocr_confidence():
    assert decision(source="VOICE_FALLBACK", ocr_confidence=None).verdict == Verdict.PASS


def test_temperature_excursion_takes_precedence_over_expiry_or_sku():
    result = decision(expiry_date=date(2026, 11, 29), sku="WRONG", ble_temp_c=9)
    assert result.reasons == ["Temperature excursion detected"]
