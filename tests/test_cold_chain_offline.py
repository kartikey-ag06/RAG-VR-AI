"""Core replay for offline captures, including lost responses and conflicts."""
import csv
import json
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import app as backend
import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_cold_chain_session import jpeg

from packs.cold_chain.hud_formatter import format_hud
from packs.cold_chain.schemas import Verdict

API = "/api/v1/packs/cold_chain"


@pytest.mark.parametrize("verdict,tone", [
    (Verdict.PASS, "GREEN"), (Verdict.QUARANTINE, "RED"), (Verdict.RETRY_WIPE_OR_VOICE, "AMBER"),
])
def test_hud_and_voice_budgets(verdict, tone):
    hud = format_hud(verdict, "An unusually long warehouse destination label for the east side " * 4)
    assert hud["tone"] == tone
    assert len(hud["headline"]) <= 28
    assert len(hud["speech"].split()) <= 18


def test_replay_uses_one_receipt_per_capture(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "offline-admin")
    client = TestClient(backend.app)
    admin = {"X-VR-Token": "offline-admin"}

    def call(method, path, body=None, *, key=admin, status=200, **kwargs):
        response = client.request(method, path, headers=key, json=body, **kwargs)
        assert response.status_code == status, response.text
        return response

    tenant = "offline-" + uuid4().hex[:8]
    call("POST", "/api/core/tenants", {"id": tenant, "name": tenant})
    call("PUT", f"/api/core/tenants/{tenant}/packs/cold_chain", {"enabled": True})

    def role(name, *scopes):
        secret = call("POST", "/api/core/keys", {"name": name, "tenant_id": tenant,
                      "scopes": ["cold_chain:" + name, *scopes]}).json()["secret"]
        return {"Authorization": "Bearer " + secret}

    receiver = role("receive")
    reviewer = role("review")
    publisher = role("publish", "knowledge:read", "knowledge:write")
    clause = "CC-4: frozen pilot receiving."
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((30, 40), clause)
        files = {"file": ("pilot.pdf", pdf.tobytes(), "application/pdf")}
    documents = API + "/sop/documents"
    uid = call("POST", documents, key=publisher, files=files).json()["uid"]
    for _ in range(100):
        if any(doc["uid"] == uid for doc in call("GET", documents, key=publisher).json()["documents"]):
            break
        time.sleep(.1)
    else:
        pytest.fail("SOP did not finish indexing")
    call("PUT", API + "/sop/rules", {"sku": "Frozen", "source": "Pilot SOP", "min_c": -25, "max_c": -15,
         "shelf_days": 7, "product_name": "Frozen Pilot", "strip_pass_state": "WHITE", "assigned_bay": "F4",
         "quarantine_zone": "Q1", "sop_clause_id": "CC-4", "sop_uid": uid, "sop_page": 1, "sop_excerpt": clause},
         key=publisher)
    order = call("POST", API + "/orders", {"number": "OFFLINE", "site": "Frozen dock",
                 "pallets": [{"pallet_id": item, "sku": "Frozen"} for item in ("P1", "P2", "P3")]}, key=receiver).json()
    path = API + "/orders/" + order["id"]
    order = call("POST", path + "/receiving-session", {"warehouse_zone": "SUBZERO_MINUS_20C"}, key=receiver).json()
    initial_revision = order["revision"]
    now = datetime.now(timezone.utc)

    # Online retries used to overwrite last_retry. Each failed read now stays in the immutable audit history.
    online_retry_ids = []
    for _ in range(2):
        capture_id = str(uuid4())
        online_retry_ids.append(capture_id)
        retry = call("PUT", path + "/pallets/P1/inspect", {
            "id": capture_id, "session_id": order["session_summary"]["id"], "revision": order["revision"],
            "observations": {"sku": "FROZEN", "lot_number": None, "expiry_date": None,
                             "temp_strip_state": "WHITE", "ocr_confidence": 0.2, "source": "CAMERA_OCR"},
            "jpeg": jpeg(Image.new("RGB", (240, 240), "grey")), "evidence_source": "PHONE_CAMERA",
        }, key=receiver).json()
        order = retry["order"]
        events = order["pallets"]["P1"]["audit_events"]
        assert [event["capture_id"] for event in events if event["event_type"] == "inspection_retry"] == online_retry_ids

    def capture(verdict, **updates):
        return {"session_id": order["session_summary"]["id"], "revision": order["revision"], "id": str(uuid4()),
                "captured_at": now.isoformat(), "expected_verdict": verdict,
                "jpeg": jpeg(Image.new("RGB", (240, 240), "grey")),
                "observations": {"sku": "FROZEN", "lot_number": "LOT17",
                                 "expiry_date": (now.date() + timedelta(days=60)).isoformat(),
                                 "temp_strip_state": "WHITE", "source": "MANUAL_ENTRY"}, **updates}

    def sync(pallet, capture, status=200, key=receiver):
        return call("PUT", path + f"/pallets/{pallet}/sync", capture, status=status, key=key).json()

    first = capture("PASS", evidence_source="PHONE_CAMERA")
    sync("P1", first, status=403, key=reviewer)
    sync("P1", {**first, "captured_at": (now + timedelta(days=1)).isoformat()}, status=409)
    sync("P1", {**first, "expected_verdict": "QUARANTINE"}, status=409)
    sync("P2", first, status=409)
    order = sync("P1", first)["order"]
    assert sync("P1", first)["order"] == order
    sync("P1", {**first, "note": "Changed after upload"}, status=409)
    attempt = capture("RETRY_WIPE_OR_VOICE", observations={"source": "CAMERA_OCR", "ocr_confidence": 0},
                      jpeg=jpeg(Image.new("RGB", (240, 240), "black")))
    order = sync("P2", attempt)["order"]
    assert sync("P2", attempt)["order"] == order
    order = sync("P2", capture("PASS"))["order"]
    order = sync("P3", capture("QUARANTINE", evidence_source="GLASSES_COMPANION",
                 logger={"logger_id": "BLE-4", "max_recorded_c": -20, "excursion": True}))["order"]
    assert sync("P2", attempt)["order"] == order
    assert sync("P1", {**first, "revision": order["revision"]})["order"] == order
    assert order["revision"] == initial_revision + 6
    summary = order["session_summary"]
    assert (summary["passed"], summary["retries"], summary["quarantined"], summary["pending"]) == (2, 3, 1, 0)
    archive = call("GET", path + "/export", key=reviewer)
    with ZipFile(BytesIO(archive.content)) as zipped:
        log = json.loads(zipped.read("receiving.json"))
        receipts = [receipt for pallet in log["pallets"].values()
                    for receipt in pallet["queue_receipts"].values()]
        assert len(receipts) == 4
        assert all(f"evidence/{item['evidence']}.jpg" in zipped.namelist() for item in receipts)
        retry_events = [event for event in log["pallets"]["P1"]["audit_events"]
                        if event["event_type"] == "inspection_retry"]
        assert [event["capture_id"] for event in retry_events] == online_retry_ids
        assert all(f"evidence/{event['evidence']}.jpg" in zipped.namelist() for event in retry_events)
        assert log["pallets"]["P3"]["logger_reading"]["logger_id"] == "BLE-4"
    call("GET", path + "/audit.csv", key=receiver, status=403)
    rows = list(csv.DictReader(call("GET", path + "/audit.csv", key=reviewer).text.splitlines()))
    assert [row["verdict"] for row in rows].count("PASS") == 2
    assert {row["capture_id"] for row in rows} == ({
        capture_id for pallet in order["pallets"].values() for capture_id in pallet["queue_receipts"]
    } | set(online_retry_ids))
    assert len(rows) == 6 and all(row["evidence_digest"] for row in rows)
    assert all(row["synced_at"] for row in rows if row["event_type"] == "inspection_synced")
    assert [row["capture_id"] for row in rows if row["event_type"] == "inspection_retry"] == online_retry_ids
    assert {row["evidence_source"] for row in rows if row["evidence_source"]} == {
        "PHONE_CAMERA", "GLASSES_COMPANION"
    }
    assert next(row for row in rows if row["pallet"] == "P3")["sop_clause"] == "CC-4"
