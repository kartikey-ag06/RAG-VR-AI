from uuid import uuid4
import time

import app as backend
from fastapi.testclient import TestClient


def test_delegated_membership_reading_and_document_sharing(monkeypatch):
    client = TestClient(backend.app)
    monkeypatch.setenv("ADMIN_TOKEN", "platform-test")
    admin = {"X-VR-Token": "platform-test"}
    org = "flow-" + uuid4().hex[:8]
    root = "/api/organizations/" + org
    cold = "/api/v1/packs/cold_chain"
    def call(method, path, headers, body=None, expected=200):
        result = client.request(method, path, headers=headers, json=body)
        assert result.status_code == expected, result.text
        return result.json()

    call("POST", "/api/core/tenants", admin, {"id": org, "name": "Test"})
    for product in ["cold_chain", "qsr_opening"]:
        call("PUT", f"/api/core/tenants/{org}/packs/{product}", admin, {"enabled": True})
    manager = call("POST", root + "/members", admin, {"name":"Manager", "org_admin":True})
    delegated = {"X-VR-Token": manager["token"]}
    call("GET", "/api/organizations/default/members", delegated, expected=403)
    body = {"name":"Receiver","products":{"cold_chain":["cold_chain:receive"],"qsr_opening":[]}}
    created = call("POST", root + "/members", delegated, body)
    user = {"X-VR-Token": created["token"]}
    try:
        assert client.get("/product-library").status_code == 200
        assert {p["id"] for p in call("GET", "/api/my-products", user)} == {"cold_chain", "qsr_opening"}
        call("GET", cold + "/session", user)
        doc = backend.STORE.add("Receiving.txt", b"Approved procedure", tenant_id=org)
        deadline = time.monotonic() + 30
        while not backend.STORE.page_text(doc["uid"], 1) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert call("GET", root+"/documents", delegated)[0]["uid"] == doc["uid"]
        assert call("GET", "/api/products/cold_chain/documents", user) == []
        assert doc["uid"] not in {d["uid"] for d in call("GET", "/api/v1/documents", user)["documents"]}
        sharing = root + "/documents/" + doc["uid"] + "/sharing"
        page = "/api/products/qsr_opening/documents/" + doc["uid"] + "/pages/1"
        call("PUT", sharing, delegated, {"owner":"cold_chain","shared":[]})
        call("GET", page, user, expected=404)
        owner_page = page.replace("qsr_opening", "cold_chain")
        assert call("GET", owner_page, user)["text"] == "Approved procedure"
        other = "other-" + uuid4().hex[:8]
        call("POST", "/api/core/tenants", admin, {"id": other})
        call("PUT", f"/api/core/tenants/{other}/packs/qsr_opening", admin, {"enabled": True})
        outsider = call("POST", f"/api/organizations/{other}/members", admin,
                        {"name": "Other receiver", "products": {"qsr_opening": []}})
        foreign = {"X-VR-Token": outsider["token"]}
        call("PUT", sharing, foreign, {"owner": "qsr_opening"}, expected=403)
        call("PUT", sharing, delegated, {"owner":"cold_chain","shared":["qsr_opening"]})
        call("GET", page, foreign, expected=404)
        assert call("GET", "/api/products/qsr_opening/documents", foreign) == []
        call("DELETE", f"/api/organizations/{other}/members/" + outsider["member"]["id"], admin)
        assert call("GET", page, user)["text"] == "Approved procedure"
        call("PUT", sharing, delegated, {"owner":"cold_chain","shared":[]})
        call("GET", page, user, expected=404)
        call("PUT", root+"/members/"+created["member"]["id"],delegated,{"name":"Receiver","products":{}})
        call("GET", cold+"/session",user,expected=404)
    finally:
        call("DELETE",root+"/members/"+created["member"]["id"],delegated)
        call("DELETE",root+"/members/"+manager["member"]["id"],admin)


def test_invalid_service_key_cannot_read_default_tenant_index():
    client = TestClient(backend.app)
    response = client.get("/rag/index.json", headers={"Authorization": "Bearer vrk_invalid"})
    assert response.status_code == 401
