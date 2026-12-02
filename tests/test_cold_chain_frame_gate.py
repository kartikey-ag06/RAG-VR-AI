"""Cold-Chain Phase 2 quality, barcode and verifier boundary tests."""
import json
from datetime import date
from statistics import median
from time import perf_counter
from unittest.mock import Mock

import pymupdf
import pytest
import zxingcpp
from PIL import Image, ImageDraw, ImageFilter
from reportlab.graphics.barcode import createBarcodeDrawing

from packs.cold_chain.frame_gate import assess_frame
from packs.cold_chain.pallet_extractor import extract_label, parse_gs1, read_barcode
from packs.cold_chain.rule_verifier import verify
from packs.cold_chain.schemas import ReceivingSOPRule, Verdict

GTIN = "09506000134352"
RULE = ReceivingSOPRule(
    sku="TEST17", source="Synthetic receiving SOP", min_c=2, max_c=8, shelf_days=7,
    product_name="Synthetic test item", strip_pass_state="WHITE", assigned_bay="Test Bay 4",
    quarantine_zone="Test Q1", sop_clause_id="CC-17", sop_uid="abcdef123456",
    sop_page=1, sop_excerpt="CC-17 is a synthetic test policy.", gtin=GTIN,
)


def patterned_label():
    label = Image.new("RGB", (640, 480), (183, 183, 183))
    draw = ImageDraw.Draw(label)
    for y in range(60, 420, 16):
        for x in range(95, 545, 16):
            if (x // 16 + y // 16) % 2 == 0:
                draw.rectangle((x, y, x + 7, y + 7), fill=(41, 41, 41))
    return label


def gs1_qr(text, scale=5):
    barcode = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    return Image.fromarray(zxingcpp.write_barcode_to_image(barcode, scale=scale)).convert("RGB")


def decide(observations):
    return verify(observations, RULE, expected_sku="TEST17", expected_lot="LOT17",
                  received_on=date(2026, 11, 30))


def test_local_gates_reject_blur_glare_darkness_and_duplicates_within_budget():
    sharp = patterned_label()
    quality = assess_frame(sharp)
    assert quality.reason is None
    dark = sharp.point(lambda pixel: pixel // 6)
    glare = sharp.copy()
    ImageDraw.Draw(glare).rectangle((195, 115, 435, 365), fill="white")
    cases = [
        (sharp.filter(ImageFilter.GaussianBlur(7)), None, "blur"),
        (glare, None, "glare"),
        (dark, None, "low_light"),
        (sharp, quality.dhash, "duplicate"),
        (sharp.resize((200, 200)), None, "too_small"),
    ]
    for image, previous, reason in cases:
        timings = []
        for _ in range(7):
            started = perf_counter()
            actual = assess_frame(image, previous_hash=previous)
            timings.append(perf_counter() - started)
            assert actual.reason == reason
            assert actual.to_dict()["suggest_torch"] == (reason == "low_light")
        assert median(timings) < .05


def test_reads_real_gs1_128_with_fnc1_and_variable_length_lot():
    # ReportLab encodes FNC1 as U+00F1. The decoder returns GS between the variable lot and expiry.
    drawing = createBarcodeDrawing("Code128", value=f"\xf101{GTIN}10LOT17\xf117270101", barHeight=48)
    with pymupdf.open(stream=drawing.asString("pdf"), filetype="pdf") as pdf:
        pixmap = pdf[0].get_pixmap(matrix=pymupdf.Matrix(4, 4), alpha=False)
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    scan = zxingcpp.read_barcode(image, text_mode=zxingcpp.TextMode.Plain)
    assert scan.symbology_identifier == "]C1"
    assert read_barcode(image) == {"gtin": GTIN, "expiry_date": date(2027, 1, 1), "lot_number": "LOT17"}


def test_gs1_qr_skips_ocr_and_needs_verified_strip_for_pass():
    image = gs1_qr(f"(01){GTIN}(17)270101(10)LOT17")
    ocr = Mock()
    label = extract_label(image, expected_sku=RULE.sku, expected_gtin=GTIN, ocr=ocr)
    ocr.assert_not_called()
    assert label.field_confidence == {"sku": 1.0, "lot_number": 1.0, "expiry_date": 1.0}
    assert decide(label.observations).verdict == Verdict.RETRY_WIPE_OR_VOICE
    assert decide(label.observations.model_copy(update={"temp_strip_state": "WHITE"})).verdict == Verdict.PASS
    assert decide(label.observations.model_copy(update={"temp_strip_state": "RED_BREACHED"})).verdict == Verdict.QUARANTINE


def test_ocr_fills_barcode_gaps_without_overwriting_verified_values_or_auto_passing():
    image = gs1_qr(f"(01){GTIN}(10)LOT17")
    ocr = Mock(return_value=json.dumps({
        "sku": {"value": "WRONG", "confidence": 1},
        "lot_number": {"value": "WRONG", "confidence": 1},
        "expiry_date": {"value": "2027-01-01", "confidence": .99},
        "temp_strip_state": {"value": "WHITE", "confidence": .97},
    }))
    label = extract_label(image, expected_sku=RULE.sku, expected_gtin=GTIN, ocr=ocr)
    ocr.assert_called_once()
    assert label.ocr_status == "confirmation_required"
    assert label.observations.sku == RULE.sku and label.observations.lot_number == "LOT17"
    assert label.field_confidence["expiry_date"] < .95
    assert label.field_confidence["lot_number"] == 1
    assert decide(label.observations).verdict == Verdict.RETRY_WIPE_OR_VOICE
    verified = label.observations.model_copy(update={"source": "MANUAL_ENTRY", "ocr_confidence": None})
    assert decide(verified).verdict == Verdict.PASS


@pytest.mark.parametrize("ocr", [None, Mock(return_value="unstructured"), Mock(side_effect=RuntimeError)])
def test_unavailable_or_invalid_ocr_leaves_fields_unknown(ocr):
    result = extract_label(patterned_label(), expected_sku=RULE.sku, expected_gtin=None, ocr=ocr)
    assert result.observations.lot_number is None
    assert decide(result.observations).verdict == Verdict.RETRY_WIPE_OR_VOICE


def test_invalid_gtin_checksum_and_ambiguous_date_do_not_yield_verified_values():
    assert parse_gs1("(01)09506000134353(17)270101(10)LOT17") == {}
    assert parse_gs1(f"(01){GTIN}(17)270200(10)LOT17") == {"gtin": GTIN, "lot_number": "LOT17"}


def test_sideways_glasses_label_retries_ocr_without_inventing_a_strip():
    retry = Mock(return_value=json.dumps({
        "sku": {"value": "SKU-17", "confidence": .99},
        "lot_number": {"value": "LOT17", "confidence": .99},
        "expiry_date": {"value": "2027-01-01", "confidence": .99},
    }))
    result = extract_label(patterned_label(), expected_sku=RULE.sku, expected_gtin=None,
                           ocr=lambda: "{}", rotated_ocr=retry)
    retry.assert_called_once()
    assert result.ocr_status == "confirmation_required"
    assert result.observations.lot_number == "LOT17"
    assert result.observations.expiry_date == date(2027, 1, 1)
    assert result.observations.temp_strip_state is None
    assert result.field_confidence["lot_number"] < .95
