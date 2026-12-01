"""QSR Franchise Opening Auditor: HQ publishes standards and stores, managers walk the opening with live photos,
the server checks every station, HQ sees a red / amber / green board by the deadline."""
import base64
import csv
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app as backend

API = "/api/v1/packs/qsr_opening"
client = TestClient(backend.app)
# 2026-12-01 is a Tuesday: today's day dot in the template is yellow. 08:00 in Kolkata = 02:30 UTC.
MORNING = datetime(2026, 12, 1, 2, 30, tzinfo=timezone.utc)


def pack():
    return sys.modules["vr_rag_modules.qsr_opening"]


def call(method, path, headers=None, payload=None, expected=200, **kw):
    r = client.request(method, path, headers=headers, json=payload, **kw)
    assert r.status_code == expected, r.text
    return r.json() if "json" in r.headers.get("content-type", "") else r


def photo(seed, *, dark=False, flat=False):
    """A sharp, well-lit 400x300 JPEG that is different for every seed (base64)."""
    rng = np.random.default_rng(seed)
    if flat:
        pixels = np.full((300, 400, 3), 128, dtype=np.uint8)
    else:
        pixels = rng.integers(20 if dark else 40, 30 if dark else 230, (300, 400, 3), dtype=np.uint8)
    buf = BytesIO()
    Image.fromarray(pixels).save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


@pytest.fixture
def chain(monkeypatch):
    """A chain with HQ keys, two stores (one with a location), two managers, and the clock at 08:00 Kolkata."""
    monkeypatch.setenv("ADMIN_TOKEN", "test-qsr-admin")
    admin = {"X-VR-Token": "test-qsr-admin"}
    tenant, other = ("qsr-" + uuid4().hex[:10] for _ in range(2))
    for t in (tenant, other):
        call("POST", "/api/core/tenants", admin, {"id": t, "name": t})
        call("PUT", f"/api/core/tenants/{t}/packs/qsr_opening", admin, {"enabled": True})

    def key(t, name, *scopes):
        k = call("POST", "/api/core/keys", admin, {"tenant_id": t, "name": name, "scopes": list(scopes)})
        return {"Authorization": "Bearer " + k["secret"]}, k["key"]["id"]

    c = {"tenant": tenant}
    c["hq"], _ = key(tenant, "Priya HQ", "qsr_opening:publish", "knowledge:read", "knowledge:write")
    c["ops"], _ = key(tenant, "Arjun Ops", "qsr_opening:review", "knowledge:read")
    c["asha"], c["asha_id"] = key(tenant, "Asha", "qsr_opening:operate", "knowledge:read", "ai:vision")
    c["ravi"], c["ravi_id"] = key(tenant, "Ravi", "qsr_opening:operate")
    c["nobody"], _ = key(tenant, "New manager", "qsr_opening:operate")
    c["outsider"], c["outsider_id"] = key(other, "Other chain", "qsr_opening:operate", "qsr_opening:review")
    c["clock"] = [MORNING]
    monkeypatch.setattr(pack(), "utcnow", lambda: c["clock"][0])
    std = call("GET", API + "/standards", c["hq"])
    assert std["published"] is False and len(std["standards"]["stations"]) == 6
    body = {k: std["standards"][k] for k in ("timezone", "deadline", "stations")}
    body["campaign"] = {"name": "Winter Mocha", "details": "Poster at the counter", "ends_on": "2026-12-31"}
    c["std"] = call("PUT", API + "/standards", c["hq"], body)
    call("PUT", API + "/stores/indiranagar", c["hq"], {"name": "Indiranagar", "city": "Bengaluru", "lat": 12.9784,
                                                        "lon": 77.6408, "radius_m": 300, "managers": [c["asha_id"]]})
    call("PUT", API + "/stores/koramangala", c["hq"], {"name": "Koramangala", "city": "Bengaluru", "managers": [c["ravi_id"]]})
    return c


HERE = {"lat": 12.9786, "lon": 77.6410, "accuracy_m": 25}
PASS = {"counter": True, "promo": True, "espresso": True, "chiller": 3.0, "prep": "yellow", "handwash": True}
seq = iter(range(10_000, 99_999))


def start(c, who="asha", location=HERE):
    return call("POST", API + "/openings", c[who], {"location": location} if location else {"location_error": "denied"})


def shoot(c, item, station, observation, who="asha", expected=200, image=None):
    body = {"id": str(uuid4()), "revision": item["revision"], "jpeg": image or photo(next(seq)), "observation": observation}
    return call("PUT", f'{API}/openings/{item["id"]}/stations/{station}', c[who], body, expected=expected)


def walk(c, who="asha", values=None, location=HERE):
    item = start(c, who, location)
    for sid, value in {**PASS, **(values or {})}.items():
        item = shoot(c, item, sid, value, who)
    return item


# ---------------------------------------------------------------- the whole morning
def test_opening_walkthrough_with_a_fix_on_the_spot(chain):
    c = chain
    item = start(c)
    assert item["id"] == "indiranagar--2026-12-01" and item["date"] == "2026-12-01"
    assert item["expected"]["prep"] == "Today's day dot is yellow"
    assert "Winter Mocha" in item["expected"]["promo"] and item["flags"] == []
    assert len(set(item["challenge"].values())) == 6                        # a different stamp word per station
    assert start(c)["id"] == item["id"]                                      # starting again resumes the same audit
    item = shoot(c, item, "counter", True)
    assert item["result"] == {"station": "counter", "passed": True, "flags": [], "cue": None}
    warm = shoot(c, item, "chiller", 7.0)
    assert warm["result"]["passed"] is False and warm["result"]["cue"].startswith("Move dairy")
    item = shoot(c, warm, "chiller", 3.5)                                     # moved the dairy, retook the photo
    assert item["result"]["passed"] and len(item["observations"]["chiller"]) == 2
    call("POST", f'{API}/openings/{item["id"]}/submit', c["asha"], {"revision": item["revision"]}, expected=409)
    for sid in ("promo", "espresso", "prep", "handwash"):
        item = shoot(c, item, sid, PASS[sid])
    done = call("POST", f'{API}/openings/{item["id"]}/submit', c["asha"], {"revision": item["revision"]})
    assert done["status"] == "submitted" and done["late"] is False
    assert done["summary"] | {"open": []} == {"stations": 6, "done": 6, "passed": 6, "failed": 0, "fixed": 1, "open": [], "flags": 0}
    shoot(c, done, "counter", True, expected=409)                             # sent: nothing changes any more
    board = call("GET", API + "/board", c["ops"])
    rows = {r["store"]["id"]: r for r in board["stores"]}
    assert rows["indiranagar"]["rag"] == "amber" and "fixed on the spot" in rows["indiranagar"]["reason"]
    assert rows["koramangala"]["rag"] == "waiting"                            # 08:00, the deadline is 09:00
    c["clock"][0] = MORNING + timedelta(hours=1, minutes=1)                    # 09:01
    rows = {r["store"]["id"]: r for r in call("GET", API + "/board", c["ops"])["stores"]}
    assert rows["koramangala"]["rag"] == "red" and rows["koramangala"]["reason"] == "No opening audit by the deadline"


def test_all_passed_is_green_and_a_late_audit_is_amber(chain):
    c = chain
    item = walk(c)
    call("POST", f'{API}/openings/{item["id"]}/submit', c["asha"], {"revision": item["revision"]})
    c["clock"][0] = MORNING + timedelta(hours=2)
    item = walk(c, "ravi")
    late = call("POST", f'{API}/openings/{item["id"]}/submit', c["ravi"], {"revision": item["revision"]})
    assert late["late"] is True
    rows = {r["store"]["id"]: r for r in call("GET", API + "/board", c["ops"])["stores"]}
    assert rows["indiranagar"]["rag"] == "green" and rows["indiranagar"]["reason"] == "All checks passed"
    assert rows["koramangala"]["rag"] == "amber" and "Submitted late" in rows["koramangala"]["reason"]
    assert "No location" not in rows["koramangala"]["reason"]


def test_failed_check_stays_red_until_hq_resolves_it(chain):
    c = chain
    item = walk(c, values={"prep": "red"})                                    # Tuesday is yellow, not red
    assert item["observations"]["prep"][-1]["result"] == "failed"
    call("PUT", f'{API}/openings/{item["id"]}/reviews/prep', c["ops"], {"revision": item["revision"], "status": "resolved",
                                                                       "note": "x"}, expected=409)   # not sent yet
    item = call("POST", f'{API}/openings/{item["id"]}/submit', c["asha"], {"revision": item["revision"]})
    rows = {r["store"]["id"]: r for r in call("GET", API + "/board", c["ops"])["stores"]}
    assert rows["indiranagar"]["rag"] == "red" and rows["indiranagar"]["reason"] == "1 failed check open"
    call("PUT", f'{API}/openings/{item["id"]}/reviews/counter', c["ops"], {"revision": item["revision"],
                                                                          "status": "resolved", "note": "x"}, expected=409)
    call("PUT", f'{API}/openings/{item["id"]}/reviews/prep', c["asha"], {"revision": item["revision"],
                                                                        "status": "resolved", "note": "x"}, expected=403)
    follow = call("PUT", f'{API}/openings/{item["id"]}/reviews/prep', c["ops"], {
        "revision": item["revision"], "status": "follow_up", "note": "Call the store at 10"})
    assert {r["store"]["id"]: r for r in call("GET", API + "/board", c["ops"])["stores"]}["indiranagar"]["rag"] == "red"
    call("PUT", f'{API}/openings/{item["id"]}/reviews/prep', c["ops"], {
        "revision": follow["revision"], "status": "resolved", "note": "Relabelled, photo on WhatsApp"})
    row = {r["store"]["id"]: r for r in call("GET", API + "/board", c["ops"])["stores"]}["indiranagar"]
    assert row["rag"] == "amber" and "resolved by HQ" in row["reason"]


# ---------------------------------------------------------------- anti-cheating
def test_blurry_dark_and_wrong_answers_are_refused(chain):
    c = chain
    item = start(c)
    dark = shoot(c, item, "counter", True, image=photo(1, dark=True), expected=422)
    assert dark["quality"] == "low_light" and dark["suggest_torch"] is True and "flashlight" in dark["error"]
    flat = shoot(c, item, "counter", True, image=photo(1, flat=True), expected=422)
    assert flat["quality"] == "blur"
    assert "temperature" in shoot(c, item, "chiller", True, expected=422)["error"]
    assert "colour" in shoot(c, item, "prep", "magenta", expected=422)["error"]
    assert "yes or no" in shoot(c, item, "counter", 1.0, expected=422)["error"]
    assert call("GET", f'{API}/openings/{item["id"]}', c["asha"])["observations"] == {}   # nothing was saved


def test_reused_photos_and_far_starts_are_flagged(chain):
    c = chain
    same = photo(4242)
    item = start(c, location={"lat": 12.99, "lon": 77.70, "accuracy_m": 20})   # ~6.5 km away
    assert item["flags"][0]["kind"] == "far_from_store"
    item = shoot(c, item, "counter", True, image=same)
    item = shoot(c, item, "handwash", True, image=same)                       # the counter photo again
    assert item["result"]["flags"][0]["kind"] == "same_photo"
    c["clock"][0] = MORNING + timedelta(days=1)                                # tomorrow
    tomorrow = start(c)
    tomorrow = shoot(c, tomorrow, "counter", True, image=same)                 # yesterday's photo
    assert tomorrow["result"]["flags"][0] == {"kind": "reused_photo", "text": "Looks like the Handwash station photo from 2026-12-01"}   # the latest match
    no_gps = start(c, "ravi", location=None)
    assert no_gps["flags"][0]["kind"] == "no_location" and "denied" in no_gps["flags"][0]["text"]


def test_ai_display_reading_flags_a_mismatch_but_never_decides(chain, monkeypatch):
    c = chain
    monkeypatch.setattr(pack(), "read_display", lambda ctx, request, jpeg: (7.0, "read"))
    item = shoot(c, start(c), "chiller", 3.0)
    last = item["observations"]["chiller"][-1]
    assert last["result"] == "passed" and last["ai"] == {"status": "read", "temperature_c": 7.0}
    assert last["flags"][0]["text"] == "Display read as 7 °C, manager entered 3 °C"
    # without ai:vision on the key, no reading is attempted
    monkeypatch.setattr(pack(), "read_display", lambda *a: pytest.fail("must not be called"))
    ravi = shoot(c, start(c, "ravi"), "chiller", 3.0, who="ravi")
    assert ravi["observations"]["chiller"][-1]["ai"] is None


def test_parse_display_replies():
    rules = sys.modules["vr_rag_modules.qsr_opening.rules"]
    assert rules.parse_display("6.5") == 6.5 and rules.parse_display("reads -2,0 C") == -2.0
    assert rules.parse_display("between 3 and 4") is None and rules.parse_display("") is None


# ---------------------------------------------------------------- HQ setup rules
def test_stores_and_managers(chain):
    c = chain
    assert call("POST", API + "/openings", c["nobody"], {}, expected=409)["error"].startswith("Your key is not linked")
    clash = call("PUT", API + "/stores/hsr", c["hq"], {"name": "HSR", "managers": [c["asha_id"]]}, expected=409)
    assert "already runs Indiranagar" in clash["error"]
    call("PUT", API + "/stores/hsr", c["hq"], {"name": "HSR", "managers": [c["outsider_id"]]}, expected=422)
    call("PUT", API + "/stores/HSR!", c["hq"], {"name": "HSR"}, expected=422)
    call("PUT", API + "/stores/hsr", c["hq"], {"name": "HSR", "lat": 12.9}, expected=422)
    store = call("PUT", API + "/stores/hsr", c["hq"], {"name": "HSR", "managers": []})
    call("PUT", API + "/stores/hsr", c["hq"], {"name": "HSR Layout", "managers": [], "expected_revision": 7}, expected=409)
    call("PUT", API + "/stores/hsr", c["hq"], {"name": "HSR Layout", "managers": [], "expected_revision": store["revision"]})
    managers = {m["name"]: m["store"] for m in call("GET", API + "/managers", c["hq"])["managers"]}
    assert managers == {"Asha": "Indiranagar", "Ravi": "Koramangala", "New manager": None}
    assert [s["id"] for s in call("GET", API + "/stores", c["asha"])["stores"]] == ["indiranagar"]
    call("PUT", API + "/stores/hsr", c["asha"], {"name": "x"}, expected=403)
    session = call("GET", API + "/session", c["asha"])
    assert session["store"]["id"] == "indiranagar" and session["can"] == {"manual": True, "upload_manual": False, "read_displays": True}


def test_standards_validation_and_versions(chain):
    c = chain
    std = c["std"]
    base = {k: std[k] for k in ("timezone", "deadline", "stations", "campaign")}
    bad_temp = json.loads(json.dumps(base))
    bad_temp["stations"][3]["check"].update(min_c=5, max_c=2)
    call("PUT", API + "/standards", c["hq"], {**bad_temp, "expected_version": std["version"]}, expected=422)
    call("PUT", API + "/standards", c["hq"], {**base, "timezone": "Mars/Base", "expected_version": std["version"]}, expected=422)
    dup = json.loads(json.dumps(base)); dup["stations"][1]["id"] = "counter"
    call("PUT", API + "/standards", c["hq"], {**dup, "expected_version": std["version"]}, expected=422)
    call("PUT", API + "/standards", c["hq"], {**base, "expected_version": None}, expected=409)    # stale
    call("PUT", API + "/standards", c["ops"], {**base, "expected_version": std["version"]}, expected=403)
    item = start(c)                                                           # today's audit keeps its copy
    switched = call("PUT", API + "/standards/campaign", c["hq"], {"campaign": None, "expected_version": std["version"]})
    assert switched["campaign"] is None and switched["previous_version"] == std["version"]
    assert "Winter Mocha" in call("GET", f'{API}/openings/{item["id"]}', c["asha"])["expected"]["promo"]
    assert start(c, "ravi")["expected"]["promo"] == "No campaign running: no expired promo material on display"


# ---------------------------------------------------------------- privacy, exports, manual
def test_tenants_and_stores_are_isolated(chain):
    c = chain
    item = walk(c)
    call("GET", f'{API}/openings/{item["id"]}', c["outsider"], expected=404)
    call("GET", f'{API}/openings/{item["id"]}', c["ravi"], expected=404)    # another store's manager
    assert call("GET", API + "/openings", c["ravi"])["openings"] == []
    assert [o["id"] for o in call("GET", API + "/openings", c["ops"])["openings"]] == [item["id"]]
    assert call("GET", API + "/board", c["outsider"])["stores"] == []
    digest = item["observations"]["counter"][-1]["evidence"]
    assert call("GET", f'{API}/openings/{item["id"]}/evidence/{digest}', c["asha"]).headers["content-type"] == "image/jpeg"
    call("GET", f'{API}/openings/{item["id"]}/evidence/{"0" * 64}', c["asha"], expected=404)
    call("GET", API + "/board", c["asha"], expected=403)


def test_exports_and_manual_lookup(chain):
    c = chain
    item = walk(c, values={"chiller": 6.0})
    call("GET", f'{API}/openings/{item["id"]}/export', c["ops"], expected=409)              # not sent yet
    item = call("POST", f'{API}/openings/{item["id"]}/submit', c["asha"], {"revision": item["revision"]})
    archive = ZipFile(BytesIO(call("GET", f'{API}/openings/{item["id"]}/export', c["ops"]).content))
    assert "scorecard.json" in archive.namelist() and sum(n.startswith("photos/") for n in archive.namelist()) == 6
    rows = list(csv.DictReader(io.StringIO(call("GET", API + "/board.csv", c["ops"]).text)))
    assert {r["store"]: (r["status"], r["failed"]) for r in rows} == {"Indiranagar": ("red", "1"), "Koramangala": ("waiting", "")}
    call("GET", API + "/board?date=yesterday", c["ops"], expected=422)
    found = call("GET", f'{API}/openings/{item["id"]}/stations/chiller/manual', c["asha"])
    assert found["query"] == "chiller temperature limits dairy" and isinstance(found["passages"], list)
    call("GET", f'{API}/openings/{start(c, "ravi")["id"]}/stations/chiller/manual', c["ravi"], expected=403)


def test_the_page_is_served():
    page = client.get("/qsr-opening")
    assert page.status_code == 200 and "/qsr-opening/app.js" in page.text
