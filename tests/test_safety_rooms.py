"""VR training rooms (backend/packs/safety_simulator/rooms.py): the room format our team writes for each client.

Every room in the repo must load, and every kind of mistake in a room.json must be refused with a clear message -
so a typo is caught here, not by a trainee standing in a broken room.
"""
import copy
import json

import pytest

from packs.safety_simulator.rooms import ROOMS_DIR, RoomError, catalog, load_room, load_rooms

BASE = {
    "id": "test-room", "version": "1.0.0", "title": "Test room", "clients": ["acme"],
    "scene": {"objects": [
        {"id": "machine", "label": "Machine", "shape": "box", "position": [0, 0.5, -2], "size": [1, 1, 1],
         "interactive": False},
        {"id": "button", "label": "Stop button", "shape": "cylinder", "position": [0.6, 1.1, -1.5]},
        {"id": "sign", "label": "Sign", "shape": "panel", "position": [-1, 1.4, -1], "text": "Read me"},
    ]},
    "steps": [
        {"id": "read", "label": "Read the sign", "target": "sign", "instruction": "Read it.", "on_wrong": "Sign first."},
        {"id": "stop", "label": "Press stop", "target": "button", "instruction": "Stop it.", "on_wrong": "Stop it."},
    ],
}


def write(tmp_path, room, folder=None):
    d = tmp_path / (folder or room["id"])
    d.mkdir(parents=True, exist_ok=True)
    (d / "room.json").write_text(json.dumps(room), "utf-8")
    return d


def edit(**changes):
    room = copy.deepcopy(BASE)
    for path, value in changes.items():
        node, keys = room, path.split("__")
        for k in keys[:-1]:
            node = node[int(k)] if k.isdigit() else node[k]
        last = keys[-1]
        node[int(last) if last.isdigit() else last] = value
    return room


def refused(tmp_path, room, *words, folder=None):
    with pytest.raises(RoomError) as exc:
        load_room(write(tmp_path, room, folder))
    for w in words:
        assert w in str(exc.value), str(exc.value)


# ---------------------------------------------------------------- the rooms in the repo
def test_every_shipped_room_is_valid():
    rooms = load_rooms()
    folders = sorted(p.name for p in ROOMS_DIR.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    assert sorted(rooms) == folders and {"loto-conveyor", "forklift-pre-use-check"} <= set(rooms)
    for room in rooms.values():
        assert room.steps and len(room.revision) == 12


def test_defaults_fill_in_environment_and_scoring(tmp_path):
    room = load_room(write(tmp_path, BASE))
    assert room.scoring.start == 100 and room.scoring.penalty == 10 and room.scoring.pass_mark == 80
    assert room.scene.environment.size == (10.0, 3.2, 8.0)


# ---------------------------------------------------------------- who may use a room
def test_catalog_shows_a_client_only_its_own_rooms(tmp_path):
    write(tmp_path, BASE)
    write(tmp_path, edit(id="shared-demo", clients=["*"]))
    write(tmp_path, edit(id="other-client", clients=["globex"]))
    rooms = load_rooms(tmp_path)
    assert {r["id"] for r in catalog(rooms, "acme")} == {"test-room", "shared-demo"}
    assert {r["id"] for r in catalog(rooms, "globex")} == {"other-client", "shared-demo"}
    assert {r["id"] for r in catalog(rooms, "initech")} == {"shared-demo"}


def test_public_view_hides_the_client_list_and_carries_the_revision(tmp_path):
    room = load_room(write(tmp_path, BASE))
    data = room.public()
    assert "clients" not in data and data["revision"] == room.revision and len(data["steps"]) == 2


def test_revision_changes_with_any_edit(tmp_path):
    a = load_room(write(tmp_path, BASE))
    b = load_room(write(tmp_path / "x", edit(**{"steps__0__on_wrong": "Changed text"})))
    assert a.version == b.version and a.revision != b.revision


# ---------------------------------------------------------------- mistakes our team could make in room.json
def test_step_pointing_at_a_missing_object(tmp_path):
    refused(tmp_path, edit(**{"steps__1__target": "buton"}), "unknown object 'buton'")


def test_step_pointing_at_a_non_interactive_object(tmp_path):
    refused(tmp_path, edit(**{"steps__1__target": "machine"}), "not interactive")


def test_duplicate_ids(tmp_path):
    refused(tmp_path, edit(**{"scene__objects__1__id": "machine"}), "object ids must be unique")
    refused(tmp_path / "s", edit(**{"steps__1__id": "read"}), "step ids must be unique")


def test_object_outside_the_room(tmp_path):
    refused(tmp_path, edit(**{"scene__objects__1__position": [30, 1, -1]}), "'button'", "outside")


def test_misspelt_field_is_refused_not_ignored(tmp_path):
    room = edit()
    room["scene"]["objects"][1]["postion"] = [0, 1, 0]
    refused(tmp_path, room, "postion", "Extra inputs")


def test_bad_values(tmp_path):
    refused(tmp_path, edit(**{"scene__objects__1__color": "red"}), "color")
    refused(tmp_path / "b", edit(scoring={"start": 50, "pass_mark": 80}), "pass_mark")
    refused(tmp_path / "c", edit(version="v1"), "version")
    refused(tmp_path / "d", edit(clients=["*", "acme"]), "either")
    refused(tmp_path / "e", edit(steps=[]), "steps")


def test_shape_specific_fields(tmp_path):
    refused(tmp_path, edit(**{"scene__objects__1__text": "hello"}), "'text' is only used with shape 'panel'")
    refused(tmp_path / "m", edit(**{"scene__objects__1__shape": "model"}), "needs a 'model' file")


def test_model_files_must_be_inside_the_room_folder(tmp_path):
    room = edit(**{"scene__objects__1__shape": "model", "scene__objects__1__model": "../secret.glb"})
    (tmp_path / "secret.glb").write_bytes(b"glTF")
    refused(tmp_path, room, "must be a .glb/.gltf file")
    ok = edit(**{"scene__objects__1__shape": "model", "scene__objects__1__model": "models/valve.glb"})
    folder = write(tmp_path / "ok", ok)
    refused(tmp_path / "ok", ok, "must be a .glb/.gltf file")      # file not there yet
    (folder / "models").mkdir()
    (folder / "models" / "valve.glb").write_bytes(b"glTF")
    assert load_room(folder).scene.objects[1].model == "models/valve.glb"


def test_id_must_match_the_folder(tmp_path):
    refused(tmp_path, BASE, "must match its folder name", folder="renamed-room")


def test_broken_json(tmp_path):
    d = tmp_path / "test-room"
    d.mkdir()
    (d / "room.json").write_text("{ not json", "utf-8")
    with pytest.raises(RoomError, match="room.json"):
        load_room(d)


def test_interactive_object_labels_are_unique(tmp_path):
    # the glasses list and voice choose objects by name: two "Stop button"s could not be told apart
    refused(tmp_path, edit(**{"scene__objects__2__label": "stop BUTTON"}), "labels of interactive objects must be unique")
    room = edit(**{"scene__objects__0__label": "Stop button"})      # a non-interactive part may share a name
    assert load_room(write(tmp_path / "ok", room)).id == "test-room"


# ---------------------------------------------------------------- the room builder's tools (rooms/README.md)
TEMPLATE = ROOMS_DIR / "_template" / "room.json"


def test_template_is_a_valid_room_once_copied_and_is_never_shown_to_clients(tmp_path):
    room = json.loads(TEMPLATE.read_text("utf-8"))
    loaded = load_room(write(tmp_path, room))                  # step 1 of the guide: copy to rooms/<id>/
    assert loaded.id == "my-new-room" and loaded.clients == ["client-org-id"]
    assert "_template" not in load_rooms() and "my-new-room" not in load_rooms()


def test_check_command(tmp_path, capsys):
    from packs.safety_simulator.rooms import _check
    assert _check([]) == 0
    out = capsys.readouterr().out
    assert "OK  loto-conveyor" in out and "all clients (demo)" in out
    good = write(tmp_path, json.loads(TEMPLATE.read_text("utf-8")))
    assert _check([str(good)]) == 0 and "-> client-org-id" in capsys.readouterr().out
    bad = write(tmp_path / "b", edit(**{"steps__0__target": "sigh"}))
    assert _check([str(bad)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("FAILED") and "targets unknown object 'sigh'" in out
