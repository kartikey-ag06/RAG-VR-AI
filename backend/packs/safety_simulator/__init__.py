"""One LOTO simulation with trainer-approved, Core-indexed SOP citations."""
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import File, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from core.sdk import PolicyDenied

TRAIN = "safety_simulator:train"
PRACTICE = "safety_simulator:practice"
SCENARIO = "loto"
ACTIONS = {
    "brief": "Read the virtual assignment",
    "stop": "Stop the virtual machine",
    "lock": "Apply the virtual lock and tag",
    "verify": "Log the simulated energy check",
    "finish": "End the simulation",
}


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Citation(Payload):
    page: int = Field(ge=1)
    quote: str = Field(min_length=8, max_length=320)
    feedback: str = Field(min_length=1, max_length=240)


class Publish(Payload):
    doc_uid: str = Field(pattern=r"^[a-f0-9]{12}$")
    rules: dict[str, Citation]
    approved: StrictBool
    expected_version: UUID | None = None


class Assignment(Payload):
    id: UUID
    trainee_key_id: str = Field(pattern=r"^[a-f0-9]{12}$")
    scenario_version: UUID


class Action(Payload):
    id: UUID
    revision: int = Field(ge=0)
    action: Literal["brief", "stop", "lock", "verify", "finish"]


class Coach(Payload):
    query: str = Field(min_length=2, max_length=250)


class Review(Payload):
    revision: int = Field(ge=0)
    decision: Literal["ready_for_supervised_practice", "repeat_training"]
    note: str = Field(min_length=1, max_length=500)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def actor(principal):
    return {"id": principal.id, "name": principal.name or principal.id}


def words(text):
    return set(re.findall(r"[a-z0-9]{3,}", text.lower())) - {
        "the", "and", "for", "how", "what", "when", "should", "does", "why", "this", "with", "about",
    }


def compact(text):
    return " ".join(text.split())


def register(ctx):
    def access(request, *scopes):
        principal = ctx.principal(request)
        if not ((principal.kind == "service" and request.headers.get("authorization", "").startswith("Bearer vrk_"))
                or (principal.kind == "user" and not principal.has("admin"))):
            raise PolicyDenied("Sign in with a simulator access key", 401)
        scope = next((item for item in scopes if principal.has(item)), None)
        if scope is None:
            raise PolicyDenied("This key does not have the required simulator role", 403)
        return ctx.require(request, scope)

    def current(request):
        return ctx.kv.get(request, "scenario", SCENARIO)

    def assignment_of(request, assignment_id, principal):
        item = ctx.kv.get(request, "assignment", str(assignment_id))
        if item is None or (not principal.has(TRAIN) and item["trainee_key_id"] != principal.id):
            raise PolicyDenied("Assignment not found", 404)
        return item

    def write_assignment(request, old, patch, revision):
        updated = {**old, **patch, "revision": old["revision"] + 1}
        if old["revision"] != revision or not ctx.kv.compare_put(request, "assignment", old["id"], old, updated):
            raise PolicyDenied("This assignment changed. Reload it and try again.", 409)
        return updated

    def view(item, principal):
        if principal.has(TRAIN) or item["completed_at"]:
            return item
        # Keep the answer key private during scoring. Feedback already earned stays visible.
        return {**item, "scenario": {key: value for key, value in item["scenario"].items() if key != "rules"}}

    @ctx.router.get("/session")
    def session(request: Request):
        principal = access(request, TRAIN, PRACTICE)
        return {"actor": actor(principal), "scopes": [scope for scope in (TRAIN, PRACTICE) if principal.has(scope)],
                "actions": [{"id": key, "label": label} for key, label in ACTIONS.items()]}

    @ctx.router.get("/documents")
    def documents(request: Request):
        access(request, TRAIN)
        return {"documents": ctx.documents.list(request)}

    @ctx.router.post("/documents")
    def upload_sop(request: Request, file: UploadFile = File(...)):
        access(request, TRAIN)
        filename = Path(file.filename or "").name
        if Path(filename).suffix.lower() not in (".pdf", ".docx", ".txt"):
            raise PolicyDenied("Choose a PDF, DOCX or TXT SOP", 422)
        data = file.file.read(20 * 1024 * 1024 + 1)
        if not data or len(data) > 20 * 1024 * 1024:
            raise PolicyDenied("Choose an SOP file up to 20 MB", 422)
        try:
            entry = ctx.documents.add(request, filename, data)
        except ValueError as exc:
            raise PolicyDenied(str(exc), 422) from exc
        return {"uid": entry["uid"], "status": entry["status"]}

    @ctx.router.get("/trainees")
    def trainees(request: Request):
        access(request, TRAIN)
        return {"trainees": sorted(ctx.active_keys(request, TRAIN, PRACTICE), key=lambda item: item["name"])}

    @ctx.router.get("/documents/{uid}/pages/{page}")
    def page(request: Request, uid: str, page: int):
        access(request, TRAIN)
        doc = ctx.documents.get(request, uid)
        if not doc or not 1 <= page <= doc["pages"]:
            raise PolicyDenied("SOP page not found", 404)
        text = ctx.documents.page_text(request, uid, page)
        if not text:
            raise PolicyDenied("This page has no indexed text", 422)
        return {"text": text, "page": page, "title": doc["title"]}

    @ctx.router.get("/scenario")
    def scenario(request: Request):
        access(request, TRAIN)
        return {"scenario": current(request)}

    @ctx.router.put("/scenario")
    def publish(request: Request, body: Publish):
        principal = access(request, TRAIN)
        previous = current(request)
        expected = str(body.expected_version) if body.expected_version else None
        if expected != (previous["version"] if previous else None):
            raise PolicyDenied("The scenario changed. Reload it before publishing.", 409)
        if not body.approved or set(body.rules) != set(ACTIONS):
            raise PolicyDenied("Approve all five cited rules before publishing", 422)
        doc = ctx.documents.get(request, body.doc_uid)
        if not doc or doc["status"] != "ready":
            raise PolicyDenied("Choose an indexed SOP visible to this trainer", 404)
        rules = {}
        for action, rule in body.rules.items():
            text = ctx.documents.page_text(request, body.doc_uid, rule.page) if rule.page <= doc["pages"] else ""
            if not text or compact(rule.quote) not in compact(text):
                raise PolicyDenied(f"{ACTIONS[action]} must cite an exact excerpt from the selected SOP page", 422)
            rules[action] = {**rule.model_dump(), "quote": compact(rule.quote)}
        updated = {
            "id": SCENARIO, "title": "Virtual machine isolation", "version": str(uuid4()),
            "doc_uid": body.doc_uid, "doc_title": doc["title"], "published_at": now(),
            "published_by": actor(principal), "rules": rules,
        }
        if not ctx.kv.compare_put(request, "scenario", SCENARIO, previous, updated):
            raise PolicyDenied("The scenario changed. Reload it before publishing.", 409)
        return updated

    @ctx.router.get("/assignments")
    def assignments(request: Request):
        principal = access(request, TRAIN, PRACTICE)
        return {"assignments": [
            {key: item[key] for key in ("id", "trainee_name", "assigned_at", "completed_at", "score", "review")}
            for item in ctx.kv.list(request, "assignment", limit=1000)
            if principal.has(TRAIN) or item["trainee_key_id"] == principal.id
        ]}

    @ctx.router.post("/assignments")
    def assign(request: Request, body: Assignment):
        principal = access(request, TRAIN)
        key = str(body.id)
        existing = ctx.kv.get(request, "assignment", key)
        if existing and existing["trainee_key_id"] == body.trainee_key_id \
                and existing["scenario"]["version"] == str(body.scenario_version):
            return existing
        scenario = current(request)
        if not scenario or scenario["version"] != str(body.scenario_version):
            raise PolicyDenied("Load the published scenario before assigning it", 409)
        trainee = next((entry for entry in ctx.active_keys(request, TRAIN, PRACTICE)
                        if entry["id"] == body.trainee_key_id), None)
        if trainee is None:
            raise PolicyDenied("Choose an active trainee key in this organisation", 422)
        assignment = {
            "id": key, "trainee_name": trainee["name"], "trainee_key_id": trainee["id"],
            "scenario": scenario, "assigned_at": now(), "assigned_by": actor(principal),
            "completed_at": None, "revision": 0, "progress": 0, "score": 100, "events": [], "review": None,
        }
        if not ctx.kv.compare_put(request, "assignment", key, None, assignment):
            raise PolicyDenied("This assignment ID is already in use", 409)
        return assignment

    @ctx.router.get("/assignments/{assignment_id}")
    def get_assignment(request: Request, assignment_id: UUID):
        principal = access(request, TRAIN, PRACTICE)
        return view(assignment_of(request, assignment_id, principal), principal)

    @ctx.router.put("/assignments/{assignment_id}/actions")
    def perform(request: Request, assignment_id: UUID, body: Action):
        principal = access(request, PRACTICE)
        item = assignment_of(request, assignment_id, principal)
        if item["trainee_key_id"] != principal.id:
            raise PolicyDenied("Assignment not found", 404)
        if any(event["id"] == str(body.id) for event in item["events"]):
            return view(item, principal)
        if item["completed_at"]:
            raise PolicyDenied("This simulation has already ended", 409)
        if item["revision"] != body.revision:
            raise PolicyDenied("This assignment changed. Reload it and try again.", 409)
        # Completed actions are harmless if a controller activates the same target twice.
        action_order = tuple(ACTIONS)
        if action_order.index(body.action) < item["progress"]:
            return view(item, principal)
        expected = action_order[item["progress"]]
        passed = body.action == expected
        reference = item["scenario"]["rules"][expected]
        entry = {"id": str(body.id), "action": body.action, "passed": passed, "at": now(),
                 "feedback": reference["feedback"], "quote": reference["quote"], "page": reference["page"]}
        progress = item["progress"] + int(passed)
        delta = 0 if passed else 10
        updated = write_assignment(request, item, {
            "progress": progress, "completed_at": now() if progress == len(ACTIONS) else None,
            "score": max(0, item["score"] - delta), "events": [*item["events"], entry],
        }, body.revision)
        return view(updated, principal)

    @ctx.router.post("/assignments/{assignment_id}/coach")
    def coach(request: Request, assignment_id: UUID, body: Coach):
        principal = access(request, PRACTICE)
        item = assignment_of(request, assignment_id, principal)
        if item["trainee_key_id"] != principal.id:
            raise PolicyDenied("Assignment not found", 404)
        query = words(body.query)
        matches = []
        for key, rule in item["scenario"]["rules"].items():
            count = len(query & words(f'{ACTIONS[key]} {rule["quote"]}'))
            if count:
                matches.append((count, rule))
        ordered = sorted(matches, key=lambda match: -match[0])
        return {"source": item["scenario"]["doc_title"],
                "passages": [{"page": rule["page"], "quote": rule["quote"]} for _, rule in ordered[:2]]}

    @ctx.router.put("/assignments/{assignment_id}/review")
    def review(request: Request, assignment_id: UUID, body: Review):
        principal = access(request, TRAIN)
        item = assignment_of(request, assignment_id, principal)
        if not item["completed_at"]:
            raise PolicyDenied("Complete the simulation before recording a trainer review", 409)
        existing = item["review"]
        if existing and existing["by"]["id"] == principal.id and existing["note"] == body.note \
                and existing["decision"] == body.decision:
            return item
        if existing:
            raise PolicyDenied("This scorecard already has a trainer review", 409)
        return write_assignment(request, item, {
            "review": {"decision": body.decision, "note": body.note, "at": now(), "by": actor(principal)},
        }, body.revision)

    @ctx.router.get("/assignments/{assignment_id}/export")
    def export(request: Request, assignment_id: UUID):
        item = assignment_of(request, assignment_id, access(request, TRAIN))
        if not item["completed_at"]:
            raise PolicyDenied("Complete the simulation before exporting a scorecard", 409)
        return JSONResponse({**item, "purpose": "Simulation readiness only"}, headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="loto-{assignment_id}.json"',
        })
