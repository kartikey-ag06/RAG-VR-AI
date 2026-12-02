"""API regression for Phase 1 PDF provenance and pinned PO rules."""
import base64
import json
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import app as backend
import pymupdf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

API = "/api/v1/packs/cold_chain"


def test_labelled_sop_drafts_require_complete_unambiguous_fields():
    from packs.cold_chain.sop_ingest import draft_rules

    labelled = (
        "SKU: TEST17\nProduct name: Sample\nMin C: 2\nMax C: 8\nShelf days: 14\n"
        "Passing strip: WHITE\nAssigned bay: A4\nQuarantine zone: Q1\nClause: CC-17"
    )
    drafts = draft_rules(labelled + "\nSKU: INCOMPLETE\nMin C: -20", uid="abcdef123456", page=2, title="Sample SOP")
    assert [(item["sku"], item["sop_excerpt"], item["sop_page"]) for item in drafts] == [
        ("TEST17", "Clause: CC-17", 2)
    ]
    assert not draft_rules(labelled + "\nMax C: 12", uid="abcdef123456", page=2, title="Sample SOP")


def test_indexed_sop_and_verified_receiving(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "cold-sop-admin-test")
    client = TestClient(backend.app)
    admin = {"X-VR-Token": "cold-sop-admin-test"}

    def request(method, path, headers=admin, expected=200, **opts):
        response = client.request(method, path, headers=headers, **opts)
        assert response.status_code == expected, response.text
        return response

    def new_tenant():
        name = "cold-sop-" + uuid4().hex[:10]
        request("POST", "/api/core/tenants", json={"id": name, "name": name})
        request("PUT", f"/api/core/tenants/{name}/packs/cold_chain", json={"enabled": True})
        return name

    def token(tenant, role, with_documents=False):
        scopes = ["cold_chain:" + role]
        if with_documents:
            scopes += ["knowledge:read", "knowledge:write"]
        if role == "receive":
            scopes.append("ai:vision")
        value = request("POST", "/api/core/keys", json={
            "name": role, "tenant_id": tenant, "scopes": scopes,
        }).json()["secret"]
        return {"Authorization": "Bearer " + value}

    tenant = new_tenant()
    publisher = token(tenant, "publish", with_documents=True)
    receiver = token(tenant, "receive")
    reviewer = token(tenant, "review")
    other = token(new_tenant(), "publish", with_documents=True)
    assert request("GET", API + "/session", publisher).json()["sop_authoring"] is True
    assert request("GET", API + "/session", receiver).json()["sop_authoring"] is False

    clause = "CC-17: synthetic test receiving policy."
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((30, 40), clause + " " + tenant)
        data = pdf.tobytes()
    files = {"file": ("verified-pilot.pdf", data, "application/pdf")}
    request("POST", API + "/sop/documents", receiver, expected=403, files=files)
    doc = request("POST", API + "/sop/documents", publisher, files=files).json()
    for _ in range(100):
        if any(item["uid"] == doc["uid"] for item in request("GET", API + "/sop/documents", publisher).json()["documents"]):
            break
        time.sleep(.1)
    else:
        raise AssertionError("Test SOP was not indexed")
    page = API + f'/sop/documents/{doc["uid"]}/pages/1'
    with monkeypatch.context() as patch:
        verify = Mock(wraps=backend.IDENTITY.keys.verify)
        kv = backend.IDENTITY.keys.kv
        get = Mock(wraps=kv.kv_get)
        patch.setattr(backend.IDENTITY.keys, "verify", verify)
        patch.setattr(kv, "kv_get", get)
        assert clause in request("GET", page, publisher).json()["text"]
        verify.assert_called_once()
        grants = [args for args in get.call_args_list if args.args[0] == "document_access"]
        assert len(grants) == 1
        # A second HTTP request must still authenticate against current key state.
        assert clause in request("GET", page, publisher).json()["text"]
        assert verify.call_count == 2
    request("GET", page, other, expected=404)
    spec = {"sku": "TEST17", "source": "Approved test SOP", "min_c": 2, "max_c": 8,
            "shelf_days": 14, "product_name": "Test item", "strip_pass_state": "WHITE",
            "assigned_bay": "Test Bay 4", "quarantine_zone": "Test Q1",
            "sop_uid": doc["uid"], "sop_clause_id": "CC-17", "sop_page": 1, "sop_excerpt": clause}
    request("PUT", API + "/sop/rules", publisher, expected=422, json={**spec, "sop_excerpt": "Unverified invented clause."})
    request("PUT", API + "/sop/rules", publisher, expected=422, json={**spec, "sop_clause_id": "CC-99"})
    request("PUT", API + "/sop/rules", other, expected=422, json=spec)
    current = request("PUT", API + "/sop/rules", publisher, json=spec).json()
    manifest = {"number": "PREVIEW", "site": "Test dock", "csv_text": "pallet_id,sku\nP17,TEST17\nP18,UNPUBLISHED"}
    request("POST", API + "/orders/preview", reviewer, expected=403, json=manifest)
    preview = request("POST", API + "/orders/preview", receiver, json=manifest).json()
    assert preview["missing_rules"] == ["UNPUBLISHED"]
    assert [pallet["id"] for pallet in preview["pallets"]] == ["P17", "P18"]
    assert request("GET", API + "/orders", receiver).json()["orders"] == []
    order = request("POST", API + "/orders", receiver, json={
        "number": "JSON-TEST-17", "site": "Test dock",
        "pallets": [{"pallet_id": "P17", "sku": "TEST17", "expected_lot": "LOT17"},
                    {"pallet_id": "P18", "sku": "TEST17", "expected_lot": "LOT18"}],
    }).json()
    request("PUT", API + "/sop/rules", publisher, json={
        **spec, "max_c": 10, "expected_version": current["version"],
    })
    photo = BytesIO()
    Image.new("RGB", (180, 180), "#dddddd").save(photo, "JPEG")
    expiry = (datetime.now(timezone.utc).date() + timedelta(days=30)).isoformat()
    observation = {"sku": "TEST17", "lot_number": "LOT17", "expiry_date": expiry,
                   "temp_strip_state": "WHITE", "source": "CAMERA_OCR", "ocr_confidence": .6}
    payload = {"id": str(uuid4()), "revision": 0, "observations": observation,
               "jpeg": base64.b64encode(photo.getvalue()).decode()}
    path = API + f'/orders/{order["id"]}'
    inspection = path + "/pallets/P17/inspect"
    extraction = path + "/pallets/P17/extract"
    ocr = Mock(return_value=json.dumps({
        "sku": {"value": "TEST17", "confidence": 1},
        "lot_number": {"value": "LOT17", "confidence": .99},
        "expiry_date": {"value": expiry, "confidence": .98},
        "temp_strip_state": {"value": "WHITE", "confidence": 1},
    }))
    monkeypatch.setattr(backend.KERNEL, "vision_reader", ocr)

    def encode(image):
        stream = BytesIO()
        image.save(stream, "JPEG")
        return base64.b64encode(stream.getvalue()).decode()

    frame = {"id": str(uuid4()), "jpeg": encode(Image.new("RGB", (640, 480), "#141414"))}
    quality = request("POST", extraction, receiver, json=frame).json()["quality"]
    assert quality["reason"] == "low_light" and quality["suggest_torch"]
    ocr.assert_not_called()
    label = Image.new("RGB", (640, 480), "#b1b1b1")
    draw = ImageDraw.Draw(label)
    for y in range(80, 430, 20):
        for x in range(90, 535, 20):
            draw.rectangle((x, y, x + 8, y + 8), fill="#222222")
    frame = {"id": str(uuid4()), "jpeg": encode(label)}
    read = request("POST", extraction, receiver, json=frame).json()
    assert read["quality"]["accepted"]
    assert read["verification"]["verdict"] == "RETRY_WIPE_OR_VOICE"
    assert read["ocr_status"] == "confirmation_required"
    assert read["field_confidence"]["lot_number"] == .94
    assert request("POST", extraction, receiver, json=frame).json() == read
    duplicate = request("POST", extraction, receiver, json={**frame, "id": str(uuid4())}).json()
    assert duplicate["quality"]["reason"] == "duplicate"
    ocr.assert_called_once()
    assert request("GET", path, receiver).json() == order
    retry = request("PUT", inspection, receiver, json=payload).json()
    assert retry["verification"]["verdict"] == "RETRY_WIPE_OR_VOICE"
    assert retry["order"] == order
    payload["observations"] = {**observation, "source": "MANUAL_ENTRY", "ocr_confidence": None,
                               "manual_temp_c": 6}
    accepted = request("PUT", inspection, receiver, json=payload).json()
    record = accepted["pallets"]["P17"]["inspection"]
    assert record["verification"]["verdict"] == "PASS"
    assert record["verification"]["destination"] == "Test Bay 4"
    assert record["rule_version"] == current["version"]

    excursion = {**payload, "revision": 1, "id": str(uuid4()), "observations": {
        **observation, "source": "BLE_HYBRID", "ocr_confidence": .99, "lot_number": "LOT18", "ble_temp_c": 9,
    }}
    held = request("PUT", path + "/pallets/P18/inspect", receiver, json=excursion).json()
    held_record = held["pallets"]["P18"]["inspection"]
    assert held_record["verification"]["verdict"] == "QUARANTINE"
    assert held_record["verification"]["destination"] == "Test Q1"
    request("PUT", path + "/pallets/P18/review", reviewer, json={
        "id": str(uuid4()), "revision": 2, "decision": "reject", "reason": "Synthetic excursion",
    })
    with ZipFile(BytesIO(request("GET", path + "/export", reviewer).content)) as bundle:
        order = json.loads(bundle.read("receiving.json"))
        exported = order["pallets"]["P18"]
        assert exported["inspection"] == held_record
        assert exported["inspection"]["verification"]["cited_sop_clause"] == "CC-17"
        assert order["rules"]["TEST17"]["sop_excerpt"] == clause
        assert f'evidence/{held_record["evidence"]}.jpg' in bundle.namelist()
