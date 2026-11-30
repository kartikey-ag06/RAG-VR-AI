"""Exercise the QSR pilot through Core admin and the public pack API."""
import base64
import json
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import app as backend
from fastapi.testclient import TestClient
from PIL import Image

API = "/api/v1/packs/qsr_opening"


def test_pilot_workflow_and_tenant_controls(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-qsr-admin-token")
    client = TestClient(backend.app)
    admin = {"X-VR-Token": "test-qsr-admin-token"}
    tenant = "qsr-" + uuid4().hex[:10]
    other = "qsr-" + uuid4().hex[:10]

    def call(method, path, *, headers=None, payload=None, expected=200):
        response = client.request(method, path, headers=headers, json=payload)
        assert response.status_code == expected, response.text
        return response

    def credential(tenant_id, role):
        secret = call("POST", "/api/core/keys", headers=admin, payload={
            "tenant_id": tenant_id, "name": "Test " + role, "scopes": ["qsr_opening:" + role],
        }).json()["secret"]
        return {"Authorization": "Bearer " + secret}

    def enabled(tenant_id, value):
        call("PUT", f"/api/core/tenants/{tenant_id}/packs/qsr_opening", headers=admin, payload={"enabled": value})

    for tenant_id in (tenant, other):
        call("POST", "/api/core/tenants", headers=admin, payload={"id": tenant_id, "name": tenant_id})
    publisher = credential(tenant, "publish")
    operator = credential(tenant, "operate")
    second_operator = credential(tenant, "operate")
    reviewer = credential(tenant, "review")
    other_reviewer = credential(other, "review")
    assert "QSR Opening Audit" in call("GET", "/qsr-opening").text
    assert "QSR opening audit pilot" in call("GET", "/admin").text
    call("GET", API + "/session", headers=operator, expected=404)
    enabled(tenant, True)
    enabled(other, True)
    assert call("GET", API + "/session", headers=publisher).json()["checklist"] is None
    template = {"site": "Pilot Store", "source": "HQ opening standard v3", "min_c": 1, "max_c": 4}
    call("PUT", API + "/checklist", headers=operator, payload=template, expected=403)
    rules = call("PUT", API + "/checklist", headers=publisher, payload=template).json()
    assert len(rules["stations"]) == 5
    audit_id = str(uuid4())
    path = API + "/audits/" + audit_id
    start = {"id": audit_id, "rule_version": rules["version"]}
    initial = call("POST", API + "/audits", headers=operator, payload=start).json()
    assert call("POST", API + "/audits", headers=operator, payload=start).json() == initial
    call("GET", path, headers=second_operator, expected=404)
    call("GET", path, headers=other_reviewer, expected=404)
    call("POST", path + "/submit", headers=operator, payload={"revision": 0}, expected=409)

    # Active rules may change while a draft is open. The draft keeps the original decision thresholds.
    new = call("PUT", API + "/checklist", headers=publisher,
               payload={**template, "max_c": 9, "expected_version": rules["version"]}).json()
    assert new["version"] != rules["version"]
    call("PUT", API + "/checklist", headers=publisher, payload=template, expected=409)

    buffer = BytesIO()
    Image.new("RGB", (220, 220), "#dadad0").save(buffer, format="JPEG")
    jpeg = base64.b64encode(buffer.getvalue()).decode()
    observations = {station["id"]: 7 if station["id"] == "chiller" else True for station in rules["stations"]}
    observation_id = str(uuid4())
    invalid = {"id": observation_id, "jpeg": "invalid", "observation": 7, "revision": 0}
    call("PUT", path + "/stations/chiller", headers=operator, payload=invalid, expected=422)
    for revision, (station, value) in enumerate(observations.items()):
        payload = {"id": str(uuid4()), "jpeg": jpeg, "observation": value, "revision": revision}
        endpoint = path + "/stations/" + station
        result = call("PUT", endpoint, headers=operator, payload=payload).json()
        assert call("PUT", endpoint, headers=operator, payload=payload).json() == result
    with ThreadPoolExecutor(max_workers=2) as pool:
        def retake(observation):
            return client.put(path + "/stations/counter", headers=operator, json={
                "id": str(uuid4()), "jpeg": jpeg, "observation": observation, "revision": 5,
            }).status_code
        assert sorted(pool.map(retake, [True, True])) == [200, 409]
    call("POST", path + "/submit", headers=operator, payload={"revision": 6})
    inbox = call("GET", API + "/audits", headers=reviewer).json()["audits"]
    assert inbox[0]["id"] == audit_id and inbox[0]["failed"] == 1
    assert call("GET", API + "/audits", headers=other_reviewer).json()["audits"] == []
    review = {"revision": 7, "status": "follow_up", "note": "Maintenance notified"}
    call("PUT", path + "/reviews/chiller", headers=operator, payload=review, expected=403)
    reviewed = call("PUT", path + "/reviews/chiller", headers=reviewer, payload=review).json()
    assert reviewed["reviews"]["chiller"][0]["note"] == "Maintenance notified"
    evidence = reviewed["observations"]["chiller"][0]["evidence"]
    assert call("GET", path + "/evidence/" + evidence, headers=reviewer).content.startswith(b"\xff\xd8")
    call("GET", path + "/evidence/" + evidence, headers=other_reviewer, expected=404)
    call("GET", path + "/export", headers=operator, expected=403)
    export = call("GET", path + "/export", headers=reviewer)
    with ZipFile(BytesIO(export.content)) as bundle:
        report = json.loads(bundle.read("audit.json"))
        assert report["checklist"]["version"] == rules["version"]
        assert report["observations"]["chiller"][0]["result"] == "failed"
        assert report["reviews"]["chiller"][0]["status"] == "follow_up"
        assert bundle.read("evidence/" + evidence + ".jpg").startswith(b"\xff\xd8")
    enabled(tenant, False)
    call("GET", path, headers=reviewer, expected=404)
    call("GET", path + "/evidence/" + evidence, headers=reviewer, expected=404)
    call("GET", path + "/export", headers=reviewer, expected=404)
    assert call("GET", API + "/session", headers=other_reviewer).json()["checklist"] is None
    enabled(tenant, True)
    assert call("GET", path, headers=reviewer).json() == reviewed
