"""Three-pallet receiving via the Core, with the speech provider stubbed."""
import base64
import json
import time
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import app as backend
import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_cold_chain_frame_gate import GTIN, gs1_qr, patterned_label

from packs.cold_chain.voice_fallback import parse_transcript

API = "/api/v1/packs/cold_chain"


@pytest.mark.parametrize("phrase", ["November 2027", "February 30, 2028", "November 20, 27", "2027-02-29"])
def test_voice_needs_an_unambiguous_calendar_date(phrase):
    result = parse_transcript(f"Lot 482A, expiry {phrase}, strip white")
    assert (result.lot_number, result.expiry_date, result.temp_strip_state) == ("482A", None, "WHITE")


def test_voice_accepts_single_digit_days_and_rejects_conflicting_lots():
    result = parse_transcript("SKU SKU-1, lot 482A, lot 482B, expiry November 2nd, 2028, strip white.")
    assert (result.sku, result.lot_number, result.expiry_date) == ("SKU-1", None, date(2028, 11, 2))


def jpeg(image):
    output = BytesIO()
    image.save(output, format="JPEG")
    return base64.b64encode(output.getvalue()).decode()


def test_three_pallet_receiving(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "cold-session-admin")
    expiry = datetime.now(timezone.utc).date() + timedelta(days=90)
    speech = Mock(return_value=Mock(status_code=200, **{
        "json.return_value": {"text": f"SKU SKU-1, lot 482A, expiry {expiry.isoformat()}, strip white."},
    }))
    monkeypatch.setattr(backend.AI, "transcribe", speech)
    client = TestClient(backend.app)
    admin = {"X-VR-Token": "cold-session-admin"}

    def call(method, path, headers=admin, status=200, **kwargs):
        response = client.request(method, path, headers=headers, **kwargs)
        assert response.status_code == status, response.text
        return response

    tenant = "cold-session-" + uuid4().hex[:8]
    call("POST", "/api/core/tenants", json={"id": tenant, "name": tenant})
    call("PUT", f"/api/core/tenants/{tenant}/packs/cold_chain", json={"enabled": True})

    def key(role, *scopes):
        secret = call("POST", "/api/core/keys", json={"name": role, "tenant_id": tenant,
                      "scopes": ["cold_chain:" + role, *scopes]}).json()["secret"]
        return {"Authorization": "Bearer " + secret}

    receiver = key("receive", "ai:vision", "ai:speech")
    receiver_no_speech = key("receive")
    reviewer = key("review")
    assert call("GET", API + "/session", receiver).json()["voice_fallback"]
    publisher = key("publish", "knowledge:read", "knowledge:write")
    clause = "CC-17 applies to the frozen pilot."
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((30, 40), clause)
        file = ("frozen-pilot.pdf", pdf.tobytes(), "application/pdf")
    documents = API + "/sop/documents"
    uid = call("POST", documents, publisher, files={"file": file}).json()["uid"]
    for _ in range(100):
        if any(doc["uid"] == uid for doc in call("GET", documents, publisher).json()["documents"]):
            break
        time.sleep(.1)
    else:
        pytest.fail("Synthetic SOP was not indexed")
    rule = {
        "sku": "SKU-1", "source": "Synthetic session SOP", "min_c": -25, "max_c": -15, "shelf_days": 7,
        "product_name": "Test pallet", "strip_pass_state": "WHITE", "assigned_bay": "F4",
        "quarantine_zone": "Q1", "sop_clause_id": "CC-17", "sop_uid": uid,
        "sop_page": 1, "sop_excerpt": clause, "gtin": GTIN,
    }
    call("PUT", API + "/sop/rules", publisher, json=rule)
    order = call("POST", API + "/orders", receiver, json={
        "number": "PHASE3-PO", "site": "Frozen pilot",
        "pallets": [{"pallet_id": pallet, "sku": "SKU-1", "expected_lot": "482A"}
                    for pallet in ("P1", "P2", "P3")],
    }).json()
    path = API + "/orders/" + order["id"]
    start = {"warehouse_zone": "SUBZERO_MINUS_20C"}
    call("POST", path + "/receiving-session", reviewer, status=403, json=start)
    order = call("POST", path + "/receiving-session", receiver, json=start).json()
    session_id = order["session_summary"]["id"]
    assert call("POST", path + "/receiving-session", receiver, json=start).json() == order

    def pallet_path(number, suffix):
        return f"{path}/pallets/P{number}/{suffix}"

    def inspection(observations, photo):
        return {"id": str(uuid4()), "revision": order["revision"], "session_id": session_id,
                "jpeg": photo, "observations": observations}

    label = patterned_label()
    qr = gs1_qr(f"(01){GTIN}(17){expiry:%y%m%d}(10)482A")
    label.paste(qr, (250, 130))
    photo = jpeg(label)
    barcode = call("POST", pallet_path(1, "extract"), receiver, json={"id": str(uuid4()), "jpeg": photo}).json()
    assert barcode["quality"]["accepted"] and barcode["observations"]["source"] == "CAMERA_BARCODE"
    verified = {**barcode["observations"], "temp_strip_state": "WHITE"}
    call("PUT", pallet_path(2, "inspect"), receiver, status=409, json=inspection(verified, photo))
    order = call("PUT", pallet_path(1, "inspect"), receiver, json=inspection(verified, photo)).json()
    assert order["pallets"]["P1"]["inspection"]["verification"]["verdict"] == "PASS"
    assert order["session_summary"]["active_pallet_id"] == "P2"

    dark_frame = jpeg(Image.new("RGB", (640, 480), "#161616"))
    frame = call("POST", pallet_path(2, "extract"), receiver,
                 json={"id": str(uuid4()), "jpeg": dark_frame}).json()
    assert frame["quality"]["reason"] == "low_light"
    attempted = inspection({"source": "CAMERA_OCR", "ocr_confidence": .4}, dark_frame)
    retry = call("PUT", pallet_path(2, "inspect"), receiver, json=attempted).json()
    assert retry["verification"]["verdict"] == "RETRY_WIPE_OR_VOICE"
    assert call("PUT", pallet_path(2, "inspect"), receiver, json=attempted).json() == retry
    order = retry["order"]
    assert order["session_summary"]["active_pallet_id"] == "P2" and order["session_summary"]["retries"] == 1
    options = {"params": {"session_id": session_id}, "files": {"file": ("voice.webm", b"test audio", "audio/webm")}}
    call("POST", pallet_path(2, "voice"), receiver_no_speech, status=403, **options)
    call("POST", pallet_path(3, "voice"), receiver, status=409, **options)
    spoken = call("POST", pallet_path(2, "voice"), receiver, **options).json()["observations"]
    speech.assert_called_once()
    order = call("PUT", pallet_path(2, "inspect"), receiver,
                 json=inspection({**spoken, "ocr_confidence": 1}, dark_frame)).json()
    assert order["pallets"]["P2"]["inspection"]["verification"]["verdict"] == "PASS"
    assert order["session_summary"]["active_pallet_id"] == "P3"

    logger = {"session_id": session_id, "revision": order["revision"],
              "logger_id": "BLE-17", "max_recorded_c": -20.0, "excursion": True}
    call("PUT", pallet_path(3, "logger"), reviewer, status=403, json=logger)
    call("PUT", pallet_path(3, "logger"), receiver, status=422, json={**logger, "excursion": "false"})
    order = call("PUT", pallet_path(3, "logger"), receiver, json=logger).json()
    assert call("PUT", pallet_path(3, "logger"), receiver, json=logger).json() == order
    call("PUT", pallet_path(3, "logger"), receiver, status=409, json={**logger, "excursion": False})
    order = call("PUT", pallet_path(3, "inspect"), receiver, json=inspection(
        {**verified, "ble_temp_c": -21.0, "ble_excursion": False, "manual_temp_c": -20.0}, photo)).json()
    record = order["pallets"]["P3"]["inspection"]
    assert record["verification"]["verdict"] == "QUARANTINE"
    assert record["verification"]["destination"] == "Q1"
    assert record["observations"]["ble_temp_c"] == -20 and record["observations"]["ble_excursion"]
    summary = order["session_summary"]
    assert (summary["passed"], summary["retries"], summary["quarantined"], summary["pending"]) == (2, 1, 1, 0)
    assert summary["complete"] and summary["active_pallet_id"] is None
    reviewed = call("PUT", pallet_path(3, "review"), reviewer, json={"id": str(uuid4()),
                    "revision": order["revision"], "decision": "reject", "reason": "Logger excursion"}).json()
    assert reviewed["session_summary"] == summary
    data = call("GET", path + "/export", reviewer).content
    with ZipFile(BytesIO(data)) as archive:
        exported = json.loads(archive.read("receiving.json"))
        assert exported["session_summary"] == summary
        assert exported["pallets"]["P3"]["logger_reading"]["logger_id"] == "BLE-17"
        assert "evidence/" + record["evidence"] + ".jpg" in archive.namelist()
