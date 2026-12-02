"""Core admin, receiving, hold disposition and evidence export through the public API."""
import base64
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import app as backend
from fastapi.testclient import TestClient
from PIL import Image

API = "/api/v1/packs/cold_chain"


def test_receiving_and_qa_workflow(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-cold-chain-admin-token")
    client = TestClient(backend.app)
    admin = {"X-VR-Token": "test-cold-chain-admin-token"}
    pilot, another = ["cold-" + uuid4().hex[:10] for _ in range(2)]

    def call(method, path, headers=None, payload=None, expected=200):
        response = client.request(method, path, headers=headers, json=payload)
        assert response.status_code == expected, response.text
        return response

    def key(tenant, role):
        secret = call("POST", "/api/core/keys", admin, {
            "tenant_id": tenant, "name": role, "scopes": ["cold_chain:" + role],
        }).json()["secret"]
        return {"Authorization": "Bearer " + secret}

    def toggle(tenant, enabled):
        call("PUT", f"/api/core/tenants/{tenant}/packs/cold_chain", admin, {"enabled": enabled})

    assert "Open Cold-Chain workspace" in call("GET", "/admin").text
    assert "Cold-Chain Receiving" in call("GET", "/cold-chain").text
    assert "/api/v1/packs/cold_chain" in call("GET", "/cold-chain/app.js").text
    for tenant in (pilot, another):
        call("POST", "/api/core/tenants", admin, {"id": tenant, "name": tenant})
    publisher, receiver, qa = (key(pilot, role) for role in ("publish", "receive", "review"))
    other_qa = key(another, "review")

    call("GET", API + "/session", receiver, expected=404)
    toggle(pilot, True)
    toggle(another, True)
    assert call("GET", API + "/session", receiver).json()["scopes"] == ["cold_chain:receive"]

    inbound = {"number": "PO-25", "site": "Chilled dock", "csv_text":
               "pallet_id,sku,expected_lot\nP1,FROZEN-A,LOT1\nP2,FROZEN-A,LOT2\nP3,FROZEN-A,\n"}
    call("POST", API + "/orders", receiver, inbound, expected=422)
    spec = {"sku": "FROZEN-A", "source": "Approved pilot SOP", "min_c": -25, "max_c": -18, "shelf_days": 7}
    call("PUT", API + "/rules", receiver, spec, expected=403)
    rule = call("PUT", API + "/rules", publisher, spec).json()
    call("POST", API + "/orders", receiver, {**inbound, "csv_text": "pallet_id,sku\np1,FROZEN-A\nP1,FROZEN-A"}, expected=422)
    call("POST", API + "/orders", receiver, {**inbound, "csv_text": "pallet_id,sku\nP/1,FROZEN-A"}, expected=422)
    order = call("POST", API + "/orders", receiver, inbound).json()
    assert call("POST", API + "/orders", receiver, inbound).json() == order
    call("POST", API + "/orders", receiver, {**inbound, "site": "Other dock"}, expected=409)
    path = API + "/orders/" + order["id"]
    call("GET", path, other_qa, expected=404)
    call("GET", path, publisher, expected=403)
    call("GET", API + "/orders?holds_only=true", receiver, expected=403)
    call("PUT", API + "/rules", publisher, {**spec, "max_c": -12, "expected_version": rule["version"]})

    photo = BytesIO()
    Image.new("RGB", (180, 180), "#888ddd").save(photo, "JPEG")
    jpeg = base64.b64encode(photo.getvalue()).decode()
    future = (datetime.now(timezone.utc).date() + timedelta(days=30)).isoformat()
    first = {"id": str(uuid4()), "revision": 0, "lot": "LOT1", "expires_on": future,
             "temperature_c": -20, "indicator": "clear", "jpeg": jpeg}
    accepted = call("PUT", path + "/pallets/P1/inspect", receiver, first).json()
    assert accepted["pallets"]["P1"]["status"] == "accepted"
    assert call("PUT", path + "/pallets/P1/inspect", receiver, first).json() == accepted

    second = {**first, "id": str(uuid4()), "revision": 1, "lot": "WRONG-LOT",
              "expires_on": datetime.now(timezone.utc).date().isoformat(), "temperature_c": -15, "indicator": "tripped"}
    call("PUT", path + "/pallets/P2/inspect", receiver, {**second, "revision": 0}, expected=409)
    held = call("PUT", path + "/pallets/P2/inspect", receiver, second).json()
    inspection = held["pallets"]["P2"]["inspection"]
    assert held["pallets"]["P2"]["status"] == "hold"
    assert len(inspection["hold_reasons"]) == 4
    assert inspection["rule_version"] == rule["version"]

    third = {"id": str(uuid4()), "revision": 2, "indicator": "unreadable", "jpeg": jpeg}
    missing = call("PUT", path + "/pallets/P3/inspect", receiver, third).json()
    assert len(missing["pallets"]["P3"]["inspection"]["hold_reasons"]) == 4
    assert call("GET", API + "/orders?holds_only=true", qa).json()["orders"][0]["counts"]["hold"] == 2
    assert call("GET", API + "/orders?holds_only=true", other_qa).json()["orders"] == []

    disposition = {"id": str(uuid4()), "revision": 3, "decision": "reject", "reason": "QA rejected against pilot SOP"}
    call("PUT", path + "/pallets/P2/review", receiver, disposition, expected=403)
    decided = call("PUT", path + "/pallets/P2/review", qa, disposition).json()
    assert decided["pallets"]["P2"]["status"] == "rejected"
    assert call("PUT", path + "/pallets/P2/review", qa, disposition).json() == decided
    call("PUT", path + "/pallets/P2/review", qa, {**disposition, "id": str(uuid4()), "revision": 4}, expected=409)
    release = {**disposition, "id": str(uuid4()), "revision": 4, "decision": "release",
               "reason": "Independently verified by QA"}
    released = call("PUT", path + "/pallets/P3/review", qa, release).json()
    assert released["pallets"]["P3"]["status"] == "released"
    assert call("GET", API + "/orders?holds_only=true", qa).json()["orders"] == []

    evidence = inspection["evidence"]
    photo_path = path + "/evidence/" + evidence
    call("GET", photo_path, other_qa, expected=404)
    assert call("GET", photo_path, qa).headers["content-type"] == "image/jpeg"
    call("GET", path + "/export", receiver, expected=403)
    call("GET", path + "/export", other_qa, expected=404)
    archived = call("GET", path + "/export", qa)
    with ZipFile(BytesIO(archived.content)) as bundle:
        assert json.loads(bundle.read("receiving.json")) == released
        assert bundle.read(f"evidence/{evidence}.jpg").startswith(b"\xff\xd8")
    toggle(pilot, False)
    call("GET", path, qa, expected=404)
    call("GET", photo_path, qa, expected=404)
    toggle(pilot, True)
    assert call("GET", path, receiver).json() == released
