"""The headset session accepts enrolled adapter frames and protects the web lane."""
import base64
import hashlib
import time
from datetime import date, timedelta
from uuid import uuid4

import app as backend
import pymupdf
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from PIL import Image
from test_cold_chain_frame_gate import GTIN, gs1_qr, patterned_label
from test_cold_chain_session import jpeg

API = "/api/v1/packs/cold_chain"


def test_headset_only_session_and_web_regression(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "headset-admin")
    client = TestClient(backend.app)
    admin = {"X-VR-Token": "headset-admin"}
    tenant = "headset-" + uuid4().hex[:8]

    def call(method, path, headers=admin, status=200, **kwargs):
        result = client.request(method, path, headers=headers, **kwargs)
        assert result.status_code == status, result.text
        return result.json()

    call("POST", "/api/core/tenants", json={"id": tenant, "name": "Headset test"})
    call("PUT", f"/api/core/tenants/{tenant}/packs/cold_chain", json={"enabled": True})

    keys = {}

    def key(role, *scopes):
        result = call("POST", "/api/core/keys", json={
            "name": role, "tenant_id": tenant, "scopes": [f"cold_chain:{role}", *scopes],
        })
        keys[role] = result["key"]["id"]
        return {"Authorization": "Bearer " + result["secret"]}

    receive = key("receive", "ai:speech")
    publish = key("publish", "knowledge:read", "knowledge:write")
    clause = "CC-17: approved headset test rule."
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((30, 40), clause)
        file = ("headset-test.pdf", pdf.tobytes(), "application/pdf")
    docs = API + "/sop/documents"
    uid = call("POST", docs, publish, files={"file": file})["uid"]
    for _ in range(100):
        if any(doc["uid"] == uid for doc in call("GET", docs, publish)["documents"]):
            break
        time.sleep(.1)
    else:
        raise AssertionError("SOP was not indexed")
    call("PUT", API + "/sop/rules", publish, json={
        "sku": "S17", "source": "Test SOP", "min_c": 2, "max_c": 8, "shelf_days": 7,
        "product_name": "Test carton", "strip_pass_state": "WHITE", "assigned_bay": "F4",
        "quarantine_zone": "Q1", "sop_clause_id": "CC-17", "sop_uid": uid, "sop_page": 1,
        "sop_excerpt": clause, "gtin": GTIN,
    })

    def make_order(number):
        return call("POST", API + "/orders", receive, json={
            "number": number, "site": "Test", "pallets": [
                {"pallet_id": pallet, "sku": "S17", "expected_lot": "LOT17"} for pallet in ("P1", "P2")
            ],
        })

    first = make_order("HEADSET17")
    path = API + f"/orders/{first['id']}"
    start = {"warehouse_zone": "CHILLED_2_TO_8C", "capture_mode": "HEADSET"}
    call("POST", path + "/receiving-session", receive, status=409, json=start)
    private = ec.generate_private_key(ec.SECP256R1())
    der = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    call("PUT", "/api/core/config", json={
        "key": "packs.cold_chain.headset_public_key", "value": base64.b64encode(der).decode(),
        "tenant_id": tenant,
    })
    order = call("POST", path + "/receiving-session", receive, json=start)
    session_id = order["session_summary"]["id"]
    assert order["session_summary"]["capture_mode"] == "HEADSET"
    assert call("POST", path + "/receiving-session", receive, json=start) == order
    call("POST", path + "/receiving-session", receive, status=409, json={"warehouse_zone": start["warehouse_zone"]})
    base = path + "/pallets/P1"
    spoken = call("POST", base + "/voice/transcript?session_id=" + session_id, receive, json={
        "transcript": "SKU S17, lot number LOT17, expiry date " + (date.today() + timedelta(days=90)).isoformat()
    })
    assert spoken["observations"]["source"] == "VOICE_FALLBACK"
    assert spoken["observations"]["lot_number"] == "LOT17"
    call("POST", base + "/voice/transcript?session_id=" + session_id, receive, status=422,
         json={"transcript": "unstructured words only"})
    expires = date.today() + timedelta(days=90)
    label = patterned_label()
    qr = gs1_qr(f"(01){GTIN}(17){expires:%y%m%d}(10)LOT17", scale=8).point(lambda value: 210 if value > 127 else 25)
    label.paste(qr, (205, 95))
    photo = jpeg(label)
    dark = jpeg(Image.new("RGB", (640, 480), "#111111"))

    def signed(image=photo, *, signer=private, pallet="P1"):
        frame_id = str(uuid4())
        digest = hashlib.sha256(image.encode()).hexdigest()
        contents = "\n".join(("cold-chain:headset-frame:v1", first["id"], session_id, pallet, frame_id, digest))
        signature = signer.sign(contents.encode(), ec.ECDSA(hashes.SHA256()))
        return {"id": frame_id, "session_id": session_id, "jpeg": image, "source": "GLASSES_COMPANION",
                "signature": base64.b64encode(signature).decode()}

    frame = signed()
    inspection = {"frame": frame, "revision": order["revision"], "strip_state": "WHITE", "temperature_c": 5}
    web = {"id": frame["id"], "jpeg": photo, "revision": order["revision"], "session_id": session_id,
           "observations": {"source": "MANUAL_ENTRY"}}
    call("POST", base + "/extract", receive, status=403, json={"id": frame["id"], "jpeg": photo})
    for source in ("PHONE_CAMERA", "COMPANION_IMPORT"):
        redirected = {**frame, "source": source}
        call("POST", base + "/headset/extract", receive, status=422, json=redirected)
        call("PUT", base + "/headset/inspect", receive, status=422, json={**inspection, "frame": redirected})
        call("PUT", base + "/inspect", receive, status=403, json={**web, "evidence_source": source})
    call("PUT", base + "/sync", receive, status=403, json={
        **web, "evidence_source": "GLASSES_COMPANION", "captured_at": order["session_summary"]["started_at"],
        "expected_verdict": "PASS",
    })
    call("POST", base + "/headset/extract", receive, status=403,
         json=signed(signer=ec.generate_private_key(ec.SECP256R1())))
    call("POST", base + "/headset/extract", receive, status=403, json={**frame, "jpeg": dark})
    call("POST", base + "/headset/extract", receive, status=422,
         json={k: v for k, v in frame.items() if k != "signature"})
    call("POST", base + "/headset/extract", receive, status=403, json=signed(pallet="P2"))
    call("PUT", base + "/headset/inspect", receive, status=409, json=inspection)
    rejected = signed(dark)
    assert not call("POST", base + "/headset/extract", receive, json=rejected)["quality"]["accepted"]
    call("PUT", base + "/headset/inspect", receive, status=409, json={**inspection, "frame": rejected})

    result = call("POST", base + "/headset/extract", receive, json=frame)
    assert result["quality"]["accepted"], result["quality"]
    assert result["observations"]["lot_number"] == "LOT17"
    assert call("PUT", base + "/headset/inspect", receive, json={**inspection, "ocr_confidence": 1}, status=422)
    final = call("PUT", base + "/headset/inspect", receive, json=inspection)
    assert final["verification"]["verdict"] == "PASS"
    assert final["order"]["session_summary"]["active_pallet_id"] == "P2"
    record = final["order"]["pallets"]["P1"]["inspection"]
    assert record["id"] == frame["id"] and record["headset_key_id"] == hashlib.sha256(der).hexdigest()
    assert call("PUT", base + "/headset/inspect", receive, json=inspection) == final
    second = path + "/pallets/P2/headset"
    fresh = signed(pallet="P2")
    call("POST", second + "/extract", receive, json=fresh)
    attempt = {"frame": fresh, "revision": final["order"]["revision"], "strip_state": "UNREADABLE"}
    retry = call("PUT", second + "/inspect", receive, json=attempt)
    assert retry["verification"]["verdict"] == "RETRY_WIPE_OR_VOICE"
    assert retry["order"]["session_summary"]["active_pallet_id"] == "P2"
    assert call("PUT", second + "/inspect", receive, json=attempt) == retry

    queued_frame = signed(pallet="P2")
    queued = {
        "frame": queued_frame, "revision": retry["order"]["revision"],
        "captured_at": order["session_summary"]["started_at"], "expected_verdict": "PASS",
        "observations": {"sku": "S17", "lot_number": "LOT17", "expiry_date": expires.isoformat(),
                         "temp_strip_state": "WHITE", "manual_temp_c": 5, "source": "MANUAL_ENTRY"},
    }
    pallet_two = path + "/pallets/P2"
    call("PUT", pallet_two + "/sync", receive, status=403, json={
        "id": queued_frame["id"], "session_id": session_id, "revision": queued["revision"],
        "captured_at": queued["captured_at"], "expected_verdict": "PASS", "jpeg": photo,
        "evidence_source": "GLASSES_COMPANION", "observations": queued["observations"],
    })
    call("PUT", pallet_two + "/headset/sync", receive, status=403,
         json={**queued, "frame": {**queued_frame, "jpeg": dark}})
    dark_frame = signed(dark, pallet="P2")
    call("PUT", pallet_two + "/headset/sync", receive, status=422, json={**queued, "frame": dark_frame})
    synced = call("PUT", pallet_two + "/headset/sync", receive, json=queued)
    assert synced["verification"]["verdict"] == "PASS"
    assert synced["order"]["session_summary"]["complete"] is True
    assert call("PUT", pallet_two + "/headset/sync", receive, json=queued) == synced

    normal = make_order("WEB17")
    normal_path = API + f"/orders/{normal['id']}"
    normal = call("POST", normal_path + "/receiving-session", receive, json={"warehouse_zone": start["warehouse_zone"]})
    web_base = normal_path + "/pallets/P1"
    assert call("POST", web_base + "/extract", receive, json={"id": str(uuid4()), "jpeg": photo})["quality"]["accepted"]
    result = call("PUT", web_base + "/inspect", receive, json={
        **web, "session_id": normal["session_summary"]["id"], "revision": normal["revision"],
        "evidence_source": "PHONE_CAMERA", "observations": {
            "source": "MANUAL_ENTRY", "sku": "S17", "lot_number": "LOT17", "expiry_date": expires.isoformat(),
            "temp_strip_state": "WHITE",
        },
    })
    assert result["pallets"]["P1"]["status"] == "accepted"

    assert call("DELETE", "/api/core/keys/" + keys["receive"]) == {"revoked": True}
    call("GET", path, receive, status=401)
    call("POST", second + "/extract", receive, status=401, json=queued_frame)
    call("PUT", pallet_two + "/headset/sync", receive, status=401, json=queued)
