"""Publish and run the LOTO training scenario through the Core and pack APIs."""
import time
from uuid import uuid4

import app as backend
from fastapi.testclient import TestClient

API = "/api/v1/packs/safety_simulator"
EXCERPTS = {
    "brief": "Read the virtual assignment before operating the training station.",
    "stop": "Only the virtual machine may be stopped during this simulation.",
    "lock": "The virtual lock and tag are training artifacts.",
    "verify": "The simulated energy check is scored against the training assignment.",
    "finish": "End the simulation and review the scorecard with your trainer.",
}


def test_loto_lifecycle(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-simulator-admin")
    client = TestClient(backend.app)
    admin = {"X-VR-Token": "test-simulator-admin"}
    tenant, other = ["loto-" + uuid4().hex[:12] for _ in range(2)]

    def call(method, path, headers=None, payload=None, expected=200, **kwargs):
        response = client.request(method, path, headers=headers, json=payload, **kwargs)
        assert response.status_code == expected, response.text
        return response

    def token(org, name, role):
        scopes = ["safety_simulator:" + role]
        if role == "train":
            scopes += ["knowledge:read", "knowledge:write"]
        credential = call("POST", "/api/core/keys", admin, {
            "tenant_id": org, "name": name, "scopes": scopes,
        }).json()
        return {"Authorization": "Bearer " + credential["secret"]}, credential["key"]["id"]

    def toggle(org, enabled):
        call("PUT", f"/api/core/tenants/{org}/packs/safety_simulator", admin, {"enabled": enabled})

    for org in (tenant, other):
        call("POST", "/api/core/tenants", admin, {"id": org, "name": org})
    trainer, _ = token(tenant, "Trainer", "train")
    trainee, trainee_id = token(tenant, "Trainee", "practice")
    another_trainee, _ = token(tenant, "Other trainee", "practice")
    outsider, outsider_id = token(other, "Different tenant", "practice")

    assert "Open simulator workspace" in call("GET", "/admin").text
    assert "VR Safety Simulator" in call("GET", "/safety-simulator").text
    assert "immersive-vr" in call("GET", "/safety-simulator/room.js").text
    call("GET", API + "/session", trainee, expected=404)
    toggle(tenant, True)
    toggle(other, True)
    assert outsider_id not in {item["id"] for item in call("GET", API + "/trainees", trainer).json()["trainees"]}
    path = API + "/documents"
    call("POST", path, trainee, expected=403, files={"file": ("loto.txt", "Training text", "text/plain")})
    sop = "\n".join(EXCERPTS.values()) + "\n" + tenant
    upload = call("POST", path, trainer, files={"file": ("virtual-loto.txt", sop, "text/plain")}).json()
    for _ in range(150):
        if upload["uid"] in [item["uid"] for item in call("GET", path, trainer).json()["documents"]]:
            break
        time.sleep(.05)
    else:
        raise AssertionError("The SOP did not enter the tenant's Core index")
    assert EXCERPTS["lock"] in call("GET", f'{path}/{upload["uid"]}/pages/1', trainer).json()["text"]
    call("GET", path, trainee, expected=403)

    rules = {action: {"page": 1, "quote": excerpt, "feedback": f"Training feedback for {action}."}
             for action, excerpt in EXCERPTS.items()}
    draft = {"doc_uid": upload["uid"], "rules": rules, "approved": True}
    call("PUT", API + "/scenario", trainer, {**draft, "approved": False}, expected=422)
    invalid = {**rules, "lock": {**rules["lock"], "quote": "An invented quotation"}}
    call("PUT", API + "/scenario", trainer, {**draft, "rules": invalid}, expected=422)
    published = call("PUT", API + "/scenario", trainer, draft).json()

    assignment_id = str(uuid4())
    assign = {"id": assignment_id, "trainee_key_id": trainee_id, "scenario_version": published["version"]}
    call("POST", API + "/assignments", trainer, {**assign, "trainee_key_id": outsider_id}, expected=422)
    assigned = call("POST", API + "/assignments", trainer, assign).json()
    assert call("POST", API + "/assignments", trainer, assign).json() == assigned
    call("PUT", API + "/scenario", trainer, {**draft, "expected_version": published["version"]})
    assignment = API + "/assignments/" + assignment_id
    call("GET", assignment, another_trainee, expected=404)
    call("GET", assignment, outsider, expected=404)
    assert "rules" not in call("GET", assignment, trainee).json()["scenario"]
    assert call("GET", assignment, trainer).json()["scenario"]["version"] == published["version"]
    found = call("POST", assignment + "/coach", trainee, {"query": "lock tag"}).json()
    assert found["passages"][0] == {"page": 1, "quote": EXCERPTS["lock"]}

    entry = {"id": str(uuid4()), "revision": 0, "action": "finish"}
    missed = call("PUT", assignment + "/actions", trainee, entry).json()
    assert missed["score"] == 90 and missed["progress"] == 0
    assert missed["events"][0]["quote"] == EXCERPTS["brief"]
    assert call("PUT", assignment + "/actions", trainee, entry).json() == missed
    call("PUT", assignment + "/actions", trainee, {**entry, "id": str(uuid4())}, expected=409)
    for revision, action in enumerate(EXCERPTS, start=1):
        progress = call("PUT", assignment + "/actions", trainee, {
            "id": str(uuid4()), "revision": revision, "action": action,
        }).json()
        assert progress["progress"] == revision
    assert progress["completed_at"] and progress["score"] == 90
    result = {"revision": 6, "decision": "repeat_training", "note": "Review the order with your trainer."}
    call("PUT", assignment + "/review", trainee, result, expected=403)
    reviewed = call("PUT", assignment + "/review", trainer, result).json()
    scorecard = call("GET", assignment + "/export", trainer)
    assert scorecard.json()["review"] == reviewed["review"]
    assert scorecard.json()["purpose"] == "Simulation readiness only"
    assert scorecard.json()["scenario"]["version"] == published["version"]
    toggle(tenant, False)
    call("GET", assignment, trainee, expected=404)
    toggle(tenant, True)
    assert call("GET", assignment, trainee).json() == reviewed
