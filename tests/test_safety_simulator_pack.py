"""VR Safety Simulator: trainer assigns a room, trainee practises the ordered steps, trainer reviews the scorecard."""
import json
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app as backend
from core.data.tenancy import use_tenant

API = "/api/v1/packs/safety_simulator"
LOTO = "loto-conveyor"
ROOMS_DIR = Path(backend.__file__).parent / "packs" / "safety_simulator" / "rooms"
LOTO_STEPS = [s["target"] for s in json.loads((ROOMS_DIR / LOTO / "room.json").read_text())["steps"]]

client = TestClient(backend.app)


def pack():
    return sys.modules["vr_rag_modules.safety_simulator"]


def call(method, path, headers=None, payload=None, expected=200, **kwargs):
    response = client.request(method, path, headers=headers, json=payload, **kwargs)
    assert response.status_code == expected, response.text
    return response.json() if "json" in response.headers.get("content-type", "") else response


@pytest.fixture
def org(monkeypatch):
    """A fresh organisation with the pack on, a trainer, two trainees and a trainee of another organisation."""
    monkeypatch.setenv("ADMIN_TOKEN", "test-simulator-admin")
    admin = {"X-VR-Token": "test-simulator-admin"}
    tenant, other = ["sim-" + uuid4().hex[:12] for _ in range(2)]

    def key(t, name, role):
        k = call("POST", "/api/core/keys", admin, {"tenant_id": t, "name": name, "scopes": ["safety_simulator:" + role]})
        return {"Authorization": "Bearer " + k["secret"]}, k["key"]["id"]

    for t in (tenant, other):
        call("POST", "/api/core/tenants", admin, {"id": t, "name": t})
    o = {"tenant": tenant, "other": other, "admin": admin}
    o["trainer"], _ = key(tenant, "Trainer", "train")
    o["trainee"], o["trainee_id"] = key(tenant, "Asha", "practice")
    o["trainee2"], _ = key(tenant, "Ravi", "practice")
    o["outsider"], o["outsider_id"] = key(other, "Other org trainee", "practice")
    o["other_trainer"], _ = key(other, "Other trainer", "train")
    for t in (tenant, other):
        call("PUT", f"/api/core/tenants/{t}/packs/safety_simulator", admin, {"enabled": True})
    return o


def assign(o, room_id=LOTO, trainee_id=None, expected=200):
    room = call("GET", f"{API}/rooms/{room_id}", o["trainer"])
    body = {"id": str(uuid4()), "trainee_key_id": trainee_id or o["trainee_id"], "room_id": room_id,
            "room_revision": room["revision"]}
    return call("POST", API + "/assignments", o["trainer"], body, expected=expected)


def act(o, item, object_id, expected=200, revision=None):
    body = {"id": str(uuid4()), "revision": item["revision"] if revision is None else revision, "object_id": object_id}
    return call("PUT", f'{API}/assignments/{item["id"]}/actions', o["trainee"], body, expected=expected)


def start(o, item):
    return call("POST", f'{API}/assignments/{item["id"]}/start', o["trainee"], {"revision": item["revision"]})


# ---------------------------------------------------------------- the whole flow
def test_trainer_assigns_a_room_and_the_trainee_practises_it(org):
    o = org
    assert "Safety Simulator" in call("GET", "/safety-simulator").text
    rooms = {r["id"]: r for r in call("GET", API + "/rooms", o["trainer"])["rooms"]}
    assert {LOTO, "forklift-pre-use-check"} <= set(rooms) and rooms[LOTO]["steps"] == len(LOTO_STEPS)
    call("GET", API + "/rooms", o["trainee"], expected=403)              # trainees do not browse rooms
    assert o["outsider_id"] not in {t["id"] for t in call("GET", API + "/trainees", o["trainer"])["trainees"]}

    item = assign(o)
    assert item["score"] == 100 and item["progress"] == 0 and item["room"]["revision"] == rooms[LOTO]["revision"]
    path = f'{API}/assignments/{item["id"]}'

    # the trainee sees the room but not the answer key
    seen = call("GET", path, o["trainee"])
    assert all("target" not in s and "on_wrong" not in s and "hint" not in s for s in seen["room"]["steps"])
    assert seen["room"]["steps"][0]["current"] and "instruction" in seen["room"]["steps"][0]
    assert "label" not in seen["room"]["steps"][1]                          # later steps stay hidden
    assert len(seen["room"]["scene"]["objects"]) > len(LOTO_STEPS) // 2      # the scene to draw is there
    call("GET", path, o["trainee2"], expected=404)
    call("GET", path, o["outsider"], expected=404)
    call("GET", path, o["other_trainer"], expected=404)

    act(o, seen, LOTO_STEPS[0], expected=409)                               # not started yet
    seen = start(o, seen)
    assert start(o, seen)["started_at"] == seen["started_at"]               # Start twice: harmless

    # a wrong selection: penalty + that step's feedback; the same tap twice counts once
    body = {"id": str(uuid4()), "revision": seen["revision"], "object_id": "guard"}
    wrong = call("PUT", path + "/actions", o["trainee"], body)
    assert wrong["score"] == 90 and wrong["mistakes"] == 1 and wrong["progress"] == 0
    assert wrong["events"][0]["correct"] is False and "work order" in wrong["events"][0]["feedback"].lower()
    assert call("PUT", path + "/actions", o["trainee"], body) == wrong
    act(o, wrong, LOTO_STEPS[0], expected=409, revision=seen["revision"])   # stale revision
    act(o, wrong, "belt", expected=422)                                     # not selectable
    act(o, wrong, "nothing_here", expected=422)

    # a hint is free but counted
    step2 = act(o, wrong, LOTO_STEPS[0])
    assert step2["progress"] == 1 and step2["room"]["steps"][0]["label"] == "Read the work order"
    h = call("POST", path + "/hint", o["trainee"], {"revision": step2["revision"]})
    assert "red" in h["hint"].lower() and h["assignment"]["hints"] == 1 and h["assignment"]["score"] == 90

    item = h["assignment"]
    for target in LOTO_STEPS[1:]:
        item = act(o, item, target)
    assert item["completed_at"] and item["passed"] is True and item["score"] == 90 and item["duration_s"] >= 0
    assert item["room"]["steps"][2]["target"] == "isolator"                 # answer key visible after the end
    act(o, item, LOTO_STEPS[0], expected=409)                               # finished: no more actions
    call("POST", path + "/hint", o["trainee"], {"revision": item["revision"]}, expected=409)

    mine = call("GET", API + "/assignments", o["trainee"])["assignments"]
    assert [a["id"] for a in mine] == [item["id"]] and mine[0]["passed"] is True
    assert call("GET", API + "/assignments", o["trainee2"])["assignments"] == []

    result = {"revision": item["revision"], "decision": "ready_for_supervised_practice", "note": "Good isolation."}
    call("PUT", path + "/review", o["trainee"], result, expected=403)
    reviewed = call("PUT", path + "/review", o["trainer"], result)
    assert call("PUT", path + "/review", o["trainer"], result) == reviewed   # same review again: harmless
    call("PUT", path + "/review", o["trainer"], {**result, "note": "Changed my mind"}, expected=409)
    card = call("GET", path + "/export", o["trainer"])
    assert card["review"] == reviewed["review"] and card["purpose"] == "Simulation readiness only"
    assert card["mistakes"] == 1 and card["hints"] == 1 and len(card["events"]) == len(LOTO_STEPS) + 1

    # switching the pack off hides everything; switching it back on brings it back
    call("PUT", f'/api/core/tenants/{o["tenant"]}/packs/safety_simulator', o["admin"], {"enabled": False})
    call("GET", path, o["trainee"], expected=404)
    call("PUT", f'/api/core/tenants/{o["tenant"]}/packs/safety_simulator', o["admin"], {"enabled": True})
    assert call("GET", path, o["trainee"])["review"] == reviewed["review"]


def test_too_many_mistakes_fail_the_pass_mark(org):
    o = org
    item = start(o, assign(o))
    for _ in range(3):
        item = act(o, item, "guard")                                        # 3 x -10 = 70 < pass mark 80
    for target in LOTO_STEPS:
        item = act(o, item, target)
    assert item["score"] == 70 and item["passed"] is False and item["mistakes"] == 3


def test_assigning_needs_the_current_room_version_and_an_own_trainee(org):
    o = org
    body = {"id": str(uuid4()), "trainee_key_id": o["trainee_id"], "room_id": LOTO, "room_revision": "0" * 12}
    call("POST", API + "/assignments", o["trainer"], body, expected=409)    # trainer looked at an old version
    assign(o, trainee_id=o["outsider_id"], expected=422)                    # trainee of another organisation
    call("GET", API + "/rooms/no-such-room", o["trainer"], expected=404)
    item = assign(o)
    retry = {"id": item["id"], "trainee_key_id": o["trainee_id"], "room_id": LOTO,
             "room_revision": item["room"]["revision"]}
    assert call("POST", API + "/assignments", o["trainer"], retry) == item  # network retry: same assignment


def test_a_client_only_room_is_invisible_to_other_clients(org):
    o = org
    rooms = pack().ROOMS
    data = rooms[LOTO].model_dump(mode="json")
    room = type(rooms[LOTO]).model_validate({**data, "id": "acme-private", "clients": [o["tenant"]]})
    rooms[room.id] = room
    try:
        assert "acme-private" in {r["id"] for r in call("GET", API + "/rooms", o["trainer"])["rooms"]}
        assert "acme-private" not in {r["id"] for r in call("GET", API + "/rooms", o["other_trainer"])["rooms"]}
        call("GET", API + "/rooms/acme-private", o["other_trainer"], expected=404)
        assert assign(o, room_id="acme-private")["room_id"] == "acme-private"
    finally:
        rooms.pop("acme-private", None)


def test_exam_mode_hides_the_instructions(org):
    o = org
    rooms = pack().ROOMS
    data = rooms[LOTO].model_dump(mode="json")
    exam = type(rooms[LOTO]).model_validate({**data, "id": "loto-exam", "scoring": {**data["scoring"], "mode": "exam"}})
    rooms[exam.id] = exam
    try:
        seen = call("GET", f'{API}/assignments/{assign(o, room_id="loto-exam")["id"]}', o["trainee"])
        assert seen["room"]["steps"][0]["current"] and "instruction" not in seen["room"]["steps"][0]
    finally:
        rooms.pop("loto-exam", None)


def test_time_limit(org, monkeypatch):
    o = org
    item, item2 = start(o, assign(o)), start(o, assign(o, room_id="forklift-pre-use-check"))   # 600 s / 480 s
    real = pack().clock
    monkeypatch.setattr(pack(), "clock", lambda: real() + timedelta(seconds=601))   # LOTO room: 600 s
    late = act(o, item, LOTO_STEPS[0])
    assert late["completed_at"] and late["timed_out"] is True and late["passed"] is False and late["progress"] == 0
    seen = call("GET", f'{API}/assignments/{item2["id"]}', o["trainee"])       # opening it also ends it
    assert seen["timed_out"] is True
    monkeypatch.setattr(pack(), "clock", real)
    item3 = start(o, assign(o))
    monkeypatch.setattr(pack(), "clock", lambda: real() + timedelta(seconds=601))
    listed = {a["id"]: a for a in call("GET", API + "/assignments", o["trainer"])["assignments"]}
    assert listed[item3["id"]]["timed_out"] is True and listed[item3["id"]]["completed_at"]   # lists close it too


def test_old_sop_records_are_deleted_once_per_organisation(org):
    o = org
    kv = backend.SERVICES.get("kv")
    with use_tenant(o["other"]):
        kv.kv_put("safety_simulator.scenario", "loto", {"id": "loto", "doc_uid": "a" * 12, "rules": {}})
        for i in range(3):
            kv.kv_put("safety_simulator.assignment", f"old-{i}", {"id": f"old-{i}", "trainee_key_id": "x"})
    call("GET", API + "/session", o["outsider"])                             # first use after the update
    with use_tenant(o["other"]):
        assert kv.kv_list("safety_simulator.scenario") == []
        assert kv.kv_list("safety_simulator.assignment") == []
        assert kv.kv_get("safety_simulator.migration", "sop-simulator-removed")["removed"] == 4
    # the old SOP endpoints are gone
    call("GET", API + "/documents", o["other_trainer"], expected=404)
    call("GET", API + "/scenario", o["other_trainer"], expected=404)


def test_admin_keys_and_anonymous_callers_are_refused(org):
    # the admin key belongs to the default organisation, where the pack is off: the Core refuses before the pack
    assert client.get(API + "/session", headers=org["admin"]).status_code in (401, 404)
    assert client.get(API + "/session").status_code in (401, 404)


# ---------------------------------------------------------------- 3D player files and room model files
def test_player_and_three_js_are_served_but_nothing_else():
    for path in ("/safety-simulator/player.js", "/safety-simulator/vendor/three/build/three.module.js",
                 "/safety-simulator/vendor/three/build/three.core.js",
                 "/safety-simulator/vendor/three/examples/jsm/loaders/GLTFLoader.js"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript"), path
    assert "max-age" in client.get("/safety-simulator/vendor/three/build/three.module.js").headers["cache-control"]
    font = client.get("/safety-simulator/vendor/fonts/barlow-latin-400-normal.woff2")
    assert font.status_code == 200 and font.headers["content-type"] == "font/woff2" and "max-age" in font.headers["cache-control"]
    assert client.get("/safety-simulator/vendor/fonts/OFL.txt").status_code == 404
    for path in ("/safety-simulator/vendor/three/LICENSE", "/safety-simulator/../app.py",
                 "/safety-simulator/%2e%2e/%2e%2e/app.py", "/safety-simulator/rooms/loto-conveyor/room.json",
                 "/safety-simulator/missing.js"):
        assert client.get(path).status_code == 404, path


def test_glasses_step_mode_page_is_served():
    r = client.get("/safety-simulator/glasses")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert 'name="mrbd-web-app-capable"' in r.text and "/safety-simulator/glasses.js" in r.text
    assert "no-store" in r.headers["cache-control"]
    js = client.get("/safety-simulator/glasses.js")
    assert js.status_code == 200 and "vrsim_choose_object" in js.text
    assert "target" not in js.text.replace("e.target", "")   # the page never reads the answer key
    assert client.get("/safety-simulator/glasses.html").status_code == 404


def test_room_model_files_need_a_key_of_that_client(org):
    o = org
    rooms = pack().ROOMS
    folder = ROOMS_DIR / "zz-test-files"
    (folder / "models").mkdir(parents=True)
    (folder / "models" / "pump.glb").write_bytes(b"glTF-test")
    (folder / "notes.txt").write_text("not a model")
    data = rooms[LOTO].model_dump(mode="json")
    rooms["zz-test-files"] = type(rooms[LOTO]).model_validate({**data, "id": "zz-test-files", "clients": [o["tenant"]]})
    base = API + "/rooms/zz-test-files/files/"
    try:
        r = client.get(base + "models/pump.glb", headers=o["trainee"])
        assert r.status_code == 200 and r.content == b"glTF-test" and r.headers["content-type"] == "model/gltf-binary"
        assert client.get(base + "models/pump.glb", headers=o["trainer"]).status_code == 200
        assert client.get(base + "models/pump.glb", headers=o["outsider"]).status_code == 404   # other client
        assert client.get(base + "models/pump.glb").status_code in (401, 404)                 # no key
        for bad in ("notes.txt", "room.json", "../loto-conveyor/room.json", "..%2f..%2frooms.py", "models/none.glb"):
            assert client.get(base + bad, headers=o["trainee"]).status_code == 404, bad
    finally:
        rooms.pop("zz-test-files", None)
        for f in sorted(folder.rglob("*"), reverse=True):
            f.unlink() if f.is_file() else f.rmdir()
        folder.rmdir()


# ---------------------------------------------------------------- one person, one key; one open attempt per room
def test_trainees_with_the_same_name_can_be_told_apart(org):
    o = org
    call("POST", "/api/core/keys", o["admin"], {"tenant_id": o["tenant"], "name": "Asha", "scopes": ["safety_simulator:practice"]})
    people = call("GET", API + "/trainees", o["trainer"])["trainees"]
    ashas = [t for t in people if t["name"] == "Asha"]
    assert len(ashas) == 2 and len({t["id"] for t in ashas}) == 2      # two keys, not one key listed twice
    assert all(t["created"] for t in ashas) and ashas[0]["created"] <= ashas[1]["created"]
    assert [t["name"] for t in people] == sorted(t["name"] for t in people)


def test_a_room_cannot_be_open_twice_for_the_same_trainee(org):
    o = org
    first = assign(o)
    refused = assign(o, expected=409)
    assert "Asha already has this room open" in refused["error"]
    assign(o, room_id="forklift-pre-use-check")                         # another room is fine
    assign(o, trainee_id=None, expected=409)
    item = start(o, first)                                              # finish it, then it can be assigned again
    for target in LOTO_STEPS:
        item = act(o, item, target)
    assert item["completed_at"]
    again = assign(o)
    assert again["id"] != first["id"]


def test_trainer_cancels_an_assignment_that_has_not_started(org):
    o = org
    item = assign(o)
    path = f'{API}/assignments/{item["id"]}'
    call("DELETE", path + "?revision=0", o["trainee"], expected=403)      # trainees cannot cancel
    call("DELETE", path + "?revision=7", o["trainer"], expected=409)     # stale revision
    cancelled = call("DELETE", path + f'?revision={item["revision"]}', o["trainer"])
    assert cancelled["cancelled_at"] and cancelled["cancelled_by"]["name"] == "Trainer"
    assert call("DELETE", path + "?revision=0", o["trainer"])["cancelled_at"] == cancelled["cancelled_at"]   # repeat: same
    # the trainee no longer sees it and cannot start it; the trainer still sees it, marked
    assert call("GET", API + "/assignments", o["trainee"])["assignments"] == []
    assert call("GET", path, o["trainee"], expected=410)["error"] == "Your trainer cancelled this assignment"
    call("POST", path + "/start", o["trainee"], {"revision": cancelled["revision"]}, expected=410)
    listed = call("GET", API + "/assignments", o["trainer"])["assignments"]
    assert [a["cancelled_at"] for a in listed] == [cancelled["cancelled_at"]]
    assign(o)                                                            # the room can be assigned again


def test_a_started_assignment_cannot_be_cancelled(org):
    o = org
    item = start(o, assign(o))
    r = call("DELETE", f'{API}/assignments/{item["id"]}?revision={item["revision"]}', o["trainer"], expected=409)
    assert "already started" in r["error"]
