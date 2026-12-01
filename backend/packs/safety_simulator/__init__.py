"""VR Safety Simulator: rooms built by our team per client; a trainer assigns a room, a trainee practises in it.

Flow (all under /api/v1/packs/safety_simulator):
  trainer   GET  /rooms                      rooms this client may use (rooms/<id>/room.json, see rooms.py)
            GET  /rooms/{room_id}            full room, for the trainer's preview
  both      GET  /rooms/{room_id}/files/...  the room's 3D model files (client rooms may show real equipment)
            GET  /trainees                   active trainee keys of this organisation
            POST /assignments                {id, trainee_key_id, room_id, room_revision} -> frozen copy of the room
                                             (refused while that trainee still has the same room open)
            DELETE /assignments/{id}?revision=  cancel an assignment the trainee has not started (kept for the record)
  trainee   GET  /assignments                own assignments
            GET  /assignments/{id}           the room to draw + progress (the answer key stays on the server)
            POST /assignments/{id}/start     starts the clock (time limit)
            PUT  /assignments/{id}/actions   {id, revision, object_id} -> right/wrong + feedback, score
            POST /assignments/{id}/hint      hint for the current step (no penalty, counted on the scorecard)
  trainer   PUT  /assignments/{id}/review    ready_for_supervised_practice | repeat_training
            GET  /assignments/{id}/export    scorecard JSON

Scoring is done here, never on the device: the device only says which object the trainee selected.
"""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from core.sdk import PolicyDenied

from .rooms import ROOMS_DIR, catalog, load_rooms

TRAIN = "safety_simulator:train"
PRACTICE = "safety_simulator:practice"
KIND = "room_assignment"
# Records of the old SOP-based simulator (single LOTO scenario + its assignments). Deleted once per organisation.
LEGACY_KINDS = ("scenario", "assignment")
LEGACY_DONE = ("migration", "sop-simulator-removed")
ROOMS: dict = {}                  # room id -> Room, filled from rooms/ when the pack loads


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Assign(Payload):
    id: UUID                                              # chosen by the client: a retried request is not a duplicate
    trainee_key_id: str = Field(pattern=r"^[a-f0-9]{12}$")
    room_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,47}$")
    room_revision: str = Field(pattern=r"^[a-f0-9]{12}$")  # the version the trainer looked at


class Act(Payload):
    id: UUID                                              # one id per selection: a retried tap counts once
    revision: int = Field(ge=0)
    object_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{0,39}$")


class Revision(Payload):
    revision: int = Field(ge=0)


class Review(Payload):
    revision: int = Field(ge=0)
    decision: Literal["ready_for_supervised_practice", "repeat_training"]
    note: str = Field(min_length=1, max_length=500)


def clock() -> datetime:                                  # one place to read the time (tests move it forward)
    return datetime.now(timezone.utc)


def stamp(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def actor(principal):
    return {"id": principal.id, "name": principal.name or principal.id}


def register(ctx):
    ROOMS.clear()
    ROOMS.update(load_rooms())    # an invalid room.json stops the pack from loading, with the reason on /admin
    cleaned = set()               # organisations whose old SOP records are already deleted (this process)

    # ------------------------------------------------------------------ access
    def access(request, *scopes):
        principal = ctx.principal(request)
        if not ((principal.kind == "service" and request.headers.get("authorization", "").startswith("Bearer vrk_"))
                or (principal.kind == "user" and not principal.has("admin"))):
            raise PolicyDenied("Sign in with a simulator access key", 401)
        scope = next((item for item in scopes if principal.has(item)), None)
        if scope is None:
            raise PolicyDenied("This key does not have the required simulator role", 403)
        principal = ctx.require(request, scope)
        remove_legacy(request, principal.tenant_id)
        return principal

    def remove_legacy(request, tenant):
        """Delete the old SOP simulator's records of this organisation, once (idempotent, safe to repeat)."""
        if tenant in cleaned:
            return
        if ctx.kv.get(request, *LEGACY_DONE) is None:
            removed = 0
            for kind in LEGACY_KINDS:
                while True:
                    batch = ctx.kv.list(request, kind, limit=1000)
                    if not batch:
                        break
                    for item in batch:
                        ctx.kv.delete(request, kind, item["id"])
                    removed += len(batch)
            ctx.kv.put(request, *LEGACY_DONE, {"id": LEGACY_DONE[1], "at": stamp(clock()), "removed": removed})
            if removed:
                ctx.log.info("removed %s old SOP simulator records for %s", removed, tenant)
        cleaned.add(tenant)

    def room_for(principal, room_id):
        room = ROOMS.get(room_id)
        if room is None or not room.open_to(principal.tenant_id):
            raise PolicyDenied("Room not found", 404)
        return room

    def load(request, assignment_id, principal):
        item = ctx.kv.get(request, KIND, str(assignment_id))
        if item is None or (not principal.has(TRAIN) and item["trainee_key_id"] != principal.id):
            raise PolicyDenied("Assignment not found", 404)
        if item.get("cancelled_at") and not principal.has(TRAIN):
            raise PolicyDenied("Your trainer cancelled this assignment", 410)
        return item

    def save(request, old, patch, revision):
        updated = {**old, **patch, "revision": old["revision"] + 1}
        if old["revision"] != revision or not ctx.kv.compare_put(request, KIND, old["id"], old, updated):
            raise PolicyDenied("This assignment changed. Reload it and try again.", 409)
        return updated

    # ------------------------------------------------------------------ scoring helpers
    def expired(item, at):
        limit, started = item["room"]["scoring"]["time_limit_s"], item["started_at"]
        return bool(limit and started and (at - datetime.fromisoformat(started)).total_seconds() > limit)

    def finish(item, at, timed_out=False):
        sc = item["room"]["scoring"]
        started = datetime.fromisoformat(item["started_at"]) if item["started_at"] else at
        passed = not timed_out and item["score"] >= sc["pass_mark"]
        return {"completed_at": stamp(at), "timed_out": timed_out, "passed": passed,
                "duration_s": max(0, int((at - started).total_seconds()))}

    def view(item, principal):
        """Trainers and finished attempts see everything. During an attempt the trainee does not see which object
        a step needs (that is what they are tested on), nor the hints and feedback of steps still to come."""
        if principal.has(TRAIN) or item["completed_at"]:
            return item
        room = item["room"]
        guided = room["scoring"]["mode"] == "guided"
        steps = []
        for n, step in enumerate(room["steps"]):
            if n < item["progress"]:                       # done: label shown so the trainee sees their path
                steps.append({"id": step["id"], "label": step["label"], "done": True})
            elif n == item["progress"]:
                steps.append({"id": step["id"], "current": True, "has_hint": bool(step["hint"]),
                              **({"instruction": step["instruction"]} if guided else {})})
            else:
                steps.append({"id": step["id"]})
        return {**item, "room": {**room, "steps": steps}}

    # ------------------------------------------------------------------ endpoints
    @ctx.router.get("/session")
    def session(request: Request):
        principal = access(request, TRAIN, PRACTICE)
        return {"actor": actor(principal), "scopes": [s for s in (TRAIN, PRACTICE) if principal.has(s)]}

    @ctx.router.get("/rooms")
    def list_rooms(request: Request):
        principal = access(request, TRAIN)
        return {"rooms": catalog(ROOMS, principal.tenant_id)}

    @ctx.router.get("/rooms/{room_id}")
    def get_room(request: Request, room_id: str):
        principal = access(request, TRAIN)
        return room_for(principal, room_id).public()

    FILE_TYPES = {".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".bin": "application/octet-stream",
                  ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                  ".ktx2": "image/ktx2"}

    @ctx.router.get("/rooms/{room_id}/files/{path:path}")
    def room_file(request: Request, room_id: str, path: str):
        principal = access(request, TRAIN, PRACTICE)
        room_for(principal, room_id)                       # same client check as the room itself
        folder = (ROOMS_DIR / room_id).resolve()
        f = (folder / path).resolve()
        if folder not in f.parents or f.suffix.lower() not in FILE_TYPES or f.name == "room.json" or not f.is_file():
            raise PolicyDenied("File not found", 404)
        return FileResponse(f, media_type=FILE_TYPES[f.suffix.lower()], headers={"Cache-Control": "private, max-age=3600"})

    @ctx.router.get("/trainees")
    def trainees(request: Request):
        access(request, TRAIN)
        keys = ctx.active_keys(request, TRAIN, PRACTICE)
        out = [{"id": k["id"], "name": k["name"],
                "created": stamp(datetime.fromtimestamp(k["created"], timezone.utc)) if k.get("created") else None}
               for k in keys]
        return {"trainees": sorted(out, key=lambda item: (item["name"].lower(), item["created"] or ""))}

    @ctx.router.get("/assignments")
    def assignments(request: Request):
        principal = access(request, TRAIN, PRACTICE)
        fields = ("id", "trainee_key_id", "trainee_name", "room_id", "room_title", "assigned_at", "started_at",
                  "completed_at", "timed_out", "score", "passed", "review", "cancelled_at")
        at, out = clock(), []
        for item in ctx.kv.list(request, KIND, limit=1000):
            if not (principal.has(TRAIN) or item["trainee_key_id"] == principal.id):
                continue
            if item.get("cancelled_at") and not principal.has(TRAIN):
                continue
            if not item["completed_at"] and not item.get("cancelled_at") and expired(item, at):   # time ran out: close it, so lists show the truth
                try:
                    item = save(request, item, finish(item, at, timed_out=True), item["revision"])
                except PolicyDenied:
                    pass                                          # someone else just changed it: show it as it is
            out.append({k: item.get(k) for k in fields})
        return {"assignments": out}

    @ctx.router.post("/assignments")
    def assign(request: Request, body: Assign):
        principal = access(request, TRAIN)
        key = str(body.id)
        existing = ctx.kv.get(request, KIND, key)
        if existing and existing["trainee_key_id"] == body.trainee_key_id and existing["room_id"] == body.room_id \
                and existing["room"]["revision"] == body.room_revision:
            return existing                                # same request again (e.g. network retry)
        room = room_for(principal, body.room_id)
        if room.revision != body.room_revision:
            raise PolicyDenied("This room was updated. Reload the room list before assigning it.", 409)
        trainee = next((k for k in ctx.active_keys(request, TRAIN, PRACTICE) if k["id"] == body.trainee_key_id), None)
        if trainee is None:
            raise PolicyDenied("Choose an active trainee key in this organisation", 422)
        at = clock()
        for other in ctx.kv.list(request, KIND, limit=1000):        # one open attempt per trainee and room
            if other["trainee_key_id"] == trainee["id"] and other["room_id"] == room.id \
                    and not other["completed_at"] and not other.get("cancelled_at") and not expired(other, at):
                raise PolicyDenied(f"{trainee['name']} already has this room open. They can finish it, "
                                   "or you can cancel it before assigning it again.", 409)
        item = {
            "id": key, "room_id": room.id, "room_title": room.title, "room": room.public(),
            "trainee_key_id": trainee["id"], "trainee_name": trainee["name"],
            "assigned_at": stamp(clock()), "assigned_by": actor(principal),
            "started_at": None, "completed_at": None, "timed_out": False, "passed": None, "duration_s": None,
            "revision": 0, "progress": 0, "score": room.scoring.start, "mistakes": 0, "hints": 0,
            "events": [], "review": None, "cancelled_at": None, "cancelled_by": None,
        }
        if not ctx.kv.compare_put(request, KIND, key, None, item):
            raise PolicyDenied("This assignment ID is already in use", 409)
        return item

    @ctx.router.get("/assignments/{assignment_id}")
    def get_assignment(request: Request, assignment_id: UUID):
        principal = access(request, TRAIN, PRACTICE)
        item = load(request, assignment_id, principal)
        at = clock()
        if not item["completed_at"] and expired(item, at):  # time ran out while nobody was acting
            item = save(request, item, finish(item, at, timed_out=True), item["revision"])
        return view(item, principal)

    @ctx.router.delete("/assignments/{assignment_id}")
    def cancel(request: Request, assignment_id: UUID, revision: int):
        """Cancel an assignment the trainee has not started (assigned by mistake, wrong person). It is kept, marked
        cancelled, so the record shows who cancelled it and when; the trainee no longer sees it."""
        principal = access(request, TRAIN)
        item = load(request, assignment_id, principal)
        if item.get("cancelled_at"):
            return item                                    # cancelled already: the same click again
        if item["started_at"]:
            raise PolicyDenied("The trainee has already started this room, so it can no longer be cancelled", 409)
        return save(request, item, {"cancelled_at": stamp(clock()), "cancelled_by": actor(principal)}, revision)

    def own(request, assignment_id):
        principal = access(request, PRACTICE)
        item = load(request, assignment_id, principal)
        if item["trainee_key_id"] != principal.id:
            raise PolicyDenied("Assignment not found", 404)
        return principal, item

    @ctx.router.post("/assignments/{assignment_id}/start")
    def start(request: Request, assignment_id: UUID, body: Revision):
        principal, item = own(request, assignment_id)
        if item["started_at"]:
            return view(item, principal)                   # already started: pressing Start again is harmless
        return view(save(request, item, {"started_at": stamp(clock())}, body.revision), principal)

    @ctx.router.put("/assignments/{assignment_id}/actions")
    def act(request: Request, assignment_id: UUID, body: Act):
        principal, item = own(request, assignment_id)
        if any(e["id"] == str(body.id) for e in item["events"]):
            return view(item, principal)                   # the same tap, sent twice
        if item["completed_at"]:
            raise PolicyDenied("This simulation has already ended", 409)
        if not item["started_at"]:
            raise PolicyDenied("Start the simulation first", 409)
        if item["revision"] != body.revision:
            raise PolicyDenied("This assignment changed. Reload it and try again.", 409)
        room = item["room"]
        objects = {o["id"]: o for o in room["scene"]["objects"] if o["interactive"]}
        if body.object_id not in objects:
            raise PolicyDenied("Unknown object in this room", 422)
        at = clock()
        if expired(item, at):
            return view(save(request, item, finish(item, at, timed_out=True), body.revision), principal)
        step = room["steps"][item["progress"]]
        right = body.object_id == step["target"]
        sc = room["scoring"]
        entry = {"id": str(body.id), "at": stamp(at), "step": step["id"], "object_id": body.object_id,
                 "object_label": objects[body.object_id]["label"], "correct": right,
                 "feedback": (step["on_right"] if right else step["on_wrong"])}
        patch = {"events": [*item["events"], entry],
                 "progress": item["progress"] + int(right),
                 "score": item["score"] if right else max(0, item["score"] - sc["penalty"]),
                 "mistakes": item["mistakes"] + int(not right)}
        if patch["progress"] == len(room["steps"]):
            patch.update(finish({**item, **patch}, at))
        return view(save(request, item, patch, body.revision), principal)

    @ctx.router.post("/assignments/{assignment_id}/hint")
    def hint(request: Request, assignment_id: UUID, body: Revision):
        principal, item = own(request, assignment_id)
        if item["completed_at"] or not item["started_at"]:
            raise PolicyDenied("Hints are available during the simulation", 409)
        step = item["room"]["steps"][item["progress"]]
        if not step["hint"]:
            raise PolicyDenied("This step has no hint", 404)
        updated = save(request, item, {"hints": item["hints"] + 1}, body.revision)
        return {"hint": step["hint"], "assignment": view(updated, principal)}

    @ctx.router.put("/assignments/{assignment_id}/review")
    def review(request: Request, assignment_id: UUID, body: Review):
        principal = access(request, TRAIN)
        item = load(request, assignment_id, principal)
        if not item["completed_at"]:
            raise PolicyDenied("The trainee has not finished this simulation yet", 409)
        existing = item["review"]
        if existing and existing["by"]["id"] == principal.id and existing["note"] == body.note \
                and existing["decision"] == body.decision:
            return item
        if existing:
            raise PolicyDenied("This scorecard already has a trainer review", 409)
        return save(request, item, {
            "review": {"decision": body.decision, "note": body.note, "at": stamp(clock()), "by": actor(principal)},
        }, body.revision)

    @ctx.router.get("/assignments/{assignment_id}/export")
    def export(request: Request, assignment_id: UUID):
        item = load(request, assignment_id, access(request, TRAIN))
        if not item["completed_at"]:
            raise PolicyDenied("The trainee has not finished this simulation yet", 409)
        return JSONResponse({**item, "purpose": "Simulation readiness only"}, headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="room-{item["room_id"]}-{assignment_id}.json"',
        })
