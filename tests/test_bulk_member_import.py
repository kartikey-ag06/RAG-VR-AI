import csv
import time
from uuid import uuid4

import app as backend
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def import_org(monkeypatch):
    client = TestClient(backend.app)
    monkeypatch.setenv("ADMIN_TOKEN", "synthetic-import-platform")
    platform = {"X-VR-Token": "synthetic-import-platform"}
    org = "import-" + uuid4().hex[:10]
    root = f"/api/organizations/{org}/members"
    assert client.post("/api/core/tenants", headers=platform, json={"id": org, "name": "CSV test"}).is_success
    pack = f"/api/core/tenants/{org}/packs/cold_chain"
    assert client.put(pack, headers=platform, json={"enabled": True}).is_success
    manager = client.post(root, headers=platform, json={"name": "Manager", "org_admin": True}).json()
    yield client, org, root, pack, platform, {"X-VR-Token": manager["token"]}
    for row in client.get(root, headers=platform).json():
        assert client.delete(f"{root}/{row['id']}", headers=platform).is_success


def test_csv_preview_rejects_nonmembers_and_invalid_rows(import_org):
    client, _, root, _, platform, admin = import_org
    preview = root + "/import/preview"
    source = ("name,role,products,groups,ttl_hours\n"
              "Escalation,org_admin,cold_chain,,\n"
              "Invalid,member,unknown,coolers,721\n"
              "Too,few\n")
    assert client.post(preview, json={"csv": source}).status_code == 403
    assert client.post("/api/organizations/default/members/import/preview",
                       headers=admin, json={"csv": source}).status_code == 403
    result = client.post(preview, headers=platform, json={"csv": source})
    assert result.status_code == 200
    assert result.json()["confirmation"] is None
    rows = result.json()["rows"]
    assert [row["row"] for row in rows] == [2, 3, 4]
    assert "ordinary members" in rows[0]["errors"][0]
    assert len(rows[1]["errors"]) == 2
    assert rows[2]["errors"] == ["Wrong number of columns"]
    assert len(client.get(root, headers=platform).json()) == 1
    for invalid in ('name,role,products\n"unclosed', 'name,name,role,products\n'):
        assert client.post(preview, headers=admin, json={"csv": invalid}).status_code == 422
    too_many = "name,role,products\n" + "Worker,member,cold_chain\n" * 501
    response = client.post(preview, headers=admin, json={"csv": too_many})
    assert response.status_code == 422
    assert "500" in response.json()["error"]


def test_csv_confirmation_revalidates_and_issues_only_once(import_org):
    client, org, root, pack, platform, admin = import_org
    preview, confirm = root + "/import/preview", root + "/import/confirm"
    source = ("\ufeffname,role,products,groups,ttl_hours\r\n"
              '"=QA, Receiver",member,cold_chain,Cold Room;Cold Room;Team-2,\r\n'
              "Another Receiver,user,cold_chain,,3\r\n")
    result = client.post(preview, headers=admin, json={"csv": source}).json()
    assert result["rows"][0]["ttl_hours"] == 24
    assert result["rows"][0]["groups"] == ["Cold Room", "Team-2"]
    assert len(client.get(root, headers=admin).json()) == 1
    body = {"csv": source, **result["confirmation"]}
    assert client.post(confirm, headers=platform, json=body).status_code == 409
    assert client.post(confirm, headers=admin, json=dict(body, csv=source + "\n")).status_code == 409
    assert client.put(pack, headers=platform, json={"enabled": False}).is_success
    assert client.post(confirm, headers=admin, json=body).status_code == 422
    assert client.put(pack, headers=platform, json={"enabled": True}).is_success

    response = client.post(confirm, headers=admin, json=body)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"].startswith("attachment;")
    first, second = list(csv.DictReader(response.text.splitlines()))
    assert first["name"] == "'=QA, Receiver"
    assert second["status"] == "created"
    assert client.post(confirm, headers=admin, json=body).status_code == 409
    credentials = {"X-VR-Token": first["credential"]}
    directory = client.get(root, headers=admin).text
    assert all(row["credential"] not in directory for row in (first, second))
    member = backend.AUTH.kv.kv_get("user", first["member_id"])
    assert member["role"] == "user"
    assert member["products"] == {"cold_chain": []}
    assert member["token_sha"] != first["credential"]
    assert member["credential_expires_at"] - member["created"] == 24 * 3600
    audit = [row for row in backend.AUTH.kv.kv_list("audit")
             if row.get("tenant_id") == org and row.get("action") == "member.created"]
    assert len(audit) == 3
    assert client.get("/api/my-products", headers=credentials).is_success
    assert client.get(root, headers=credentials).status_code == 403

    member["credential_expires_at"] = time.time() - 1
    backend.AUTH.kv.kv_put("user", member["id"], member)
    assert client.get("/api/my-products", headers=credentials).status_code == 401
    renewal = client.post(f"{root}/{member['id']}/renew-credential", headers=admin, json={"ttl_hours": 2})
    assert renewal.status_code == 200
    renewed = next(csv.DictReader(renewal.text.splitlines()))
    assert renewed["member_id"] == member["id"]
    assert renewed["status"] == "renewed"
    assert client.get("/api/my-products", headers={"X-VR-Token": renewed["credential"]}).is_success
    assert client.get("/api/my-products", headers=credentials).status_code == 401
