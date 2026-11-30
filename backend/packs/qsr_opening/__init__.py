"""Opening audit workflows owned by the tenant's QSR sector pack."""
import json
from datetime import datetime, timezone
from io import BytesIO
from typing import Literal
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import Request, Response
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, model_validator

from core.sdk import PolicyDenied, normalize_evidence_jpeg

OPERATE = "qsr_opening:operate"
REVIEW = "qsr_opening:review"
PUBLISH = "qsr_opening:publish"
STATIONS = [
    ("counter", "Front counter", "Display the current approved promotional material."),
    ("chiller", "Chiller", "Capture the display and enter the observed temperature in °C."),
    ("prep", "Prep station", "Check that prepared ingredients have today's required date labels."),
    ("handwash", "Handwash station", "Confirm that the handwash station is stocked and accessible."),
    ("service", "Service area", "Confirm that the service area is clean and ready to open."),
]
NO_CACHE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Checklist(Payload):
    site: str = Field(min_length=1, max_length=100)
    source: str = Field(min_length=1, max_length=240)
    notes: dict[str, str] = Field(default_factory=dict)
    min_c: FiniteFloat = Field(ge=-50, le=50)
    max_c: FiniteFloat = Field(ge=-50, le=50)
    expected_version: UUID | None = None

    @model_validator(mode="after")
    def validate_rules(self):
        if self.min_c > self.max_c:
            raise ValueError("The minimum temperature must be at or below the maximum")
        if set(self.notes) - {key for key, _, _ in STATIONS}:
            raise ValueError("Unrecognized station")
        if any(not note.strip() or len(note) > 300 for note in self.notes.values()):
            raise ValueError("Station instructions must contain 1–300 characters")
        return self


class Start(Payload):
    id: UUID
    rule_version: UUID


class Capture(Payload):
    id: UUID
    jpeg: str = Field(max_length=700_000)
    revision: int = Field(ge=0)
    observation: StrictBool | FiniteFloat
    note: str = Field(default="", max_length=300)


class Change(Payload):
    revision: int = Field(ge=0)


class Review(Change):
    status: Literal["resolved", "follow_up"]
    note: str = Field(min_length=1, max_length=500)


def register(ctx):
    def require(request, scope):
        principal = ctx.require(request, scope)
        if not ((principal.kind == "service" and request.headers.get("authorization", "").startswith("Bearer vrk_"))
                or (principal.kind == "user" and not principal.has("admin"))):
            raise PolicyDenied("Sign in with a QSR access key", 401)
        return principal

    def current_rules(request):
        return ctx.kv.get(request, "checklist", "published")

    def read_audit(request, audit_id, principal):
        audit = ctx.kv.get(request, "audit", str(audit_id))
        if audit is None or (
            audit["operator_id"] != principal.id and (not principal.has(REVIEW) or audit["status"] != "submitted")
        ):
            raise PolicyDenied("Audit not found", 404)
        return audit

    def commit(request, audit, changes, revision):
        if revision != audit["revision"]:
            raise PolicyDenied("The audit changed. Reload it and try again.", 409)
        updated = {**audit, **changes, "revision": revision + 1}
        if not ctx.kv.compare_put(request, "audit", audit["id"], audit, updated):
            raise PolicyDenied("The audit changed. Reload it and try again.", 409)
        return updated

    def actor(principal):
        return {"id": principal.id, "name": principal.name or principal.id}

    @ctx.router.get("/session")
    def session(request: Request):
        principal = ctx.principal(request)
        if not ((principal.kind == "service" and request.headers.get("authorization", "").startswith("Bearer vrk_"))
                or (principal.kind == "user" and not principal.has("admin"))):
            raise PolicyDenied("Sign in with a QSR access key", 401)
        scopes = [scope for scope in (OPERATE, REVIEW, PUBLISH) if principal.has(scope)]
        if not scopes:
            raise PolicyDenied("This credential has no QSR access", 403)
        return {"actor": actor(principal), "scopes": scopes, "checklist": current_rules(request),
                "stations": [{"id": key, "name": name, "prompt": prompt} for key, name, prompt in STATIONS]}

    @ctx.router.put("/checklist")
    def publish(request: Request, body: Checklist):
        principal = require(request, PUBLISH)
        previous = current_rules(request)
        expected = str(body.expected_version) if body.expected_version else None
        if expected != (previous["version"] if previous else None):
            raise PolicyDenied("The published checklist changed. Reload before publishing.", 409)
        rules = {
            "version": str(uuid4()), "previous_version": expected, "site": body.site,
            "source": body.source, "published_at": now(), "published_by": actor(principal),
            "stations": [{
                "id": key, "name": name, "prompt": body.notes.get(key, prompt),
                "kind": "temperature" if key == "chiller" else "confirmation",
                **({"min_c": body.min_c, "max_c": body.max_c} if key == "chiller" else {}),
            } for key, name, prompt in STATIONS],
        }
        if not ctx.kv.compare_put(request, "checklist", "published", previous, rules):
            raise PolicyDenied("The published checklist changed. Reload before publishing.", 409)
        return rules

    @ctx.router.get("/audits")
    def list_audits(request: Request):
        principal = ctx.principal(request)
        require(request, REVIEW if principal.has(REVIEW) else OPERATE)
        return {
            "audits": [
                {key: audit[key] for key in ("id", "status", "started_at", "submitted_at", "operator")}
                | {"site": audit["checklist"]["site"], "failed": sum(
                    items[-1]["result"] == "failed" for items in audit["observations"].values()
                )}
                for audit in ctx.kv.list(request, "audit", limit=1000)
                if (principal.has(REVIEW) and audit["status"] == "submitted") or audit["operator_id"] == principal.id
            ][:100]
        }

    @ctx.router.post("/audits")
    def start(request: Request, body: Start):
        principal = require(request, OPERATE)
        audit_id = str(body.id)
        if ctx.kv.get(request, "audit", audit_id):
            return read_audit(request, audit_id, principal)
        rules = current_rules(request)
        if not rules or str(body.rule_version) != rules["version"]:
            raise PolicyDenied("Load the current published checklist before starting", 409)
        audit = {
            "id": audit_id, "operator_id": principal.id, "operator": actor(principal),
            "checklist": rules, "revision": 0, "status": "draft", "started_at": now(),
            "submitted_at": None, "observations": {}, "reviews": {},
        }
        if not ctx.kv.compare_put(request, "audit", audit_id, None, audit):
            return read_audit(request, audit_id, principal)
        return audit

    @ctx.router.get("/audits/{audit_id}")
    def get_audit(request: Request, audit_id: UUID):
        principal = ctx.principal(request)
        return read_audit(request, audit_id, require(request, REVIEW if principal.has(REVIEW) else OPERATE))

    @ctx.router.put("/audits/{audit_id}/stations/{station_id}")
    def capture(request: Request, audit_id: UUID, station_id: str, body: Capture):
        principal = require(request, OPERATE)
        audit = read_audit(request, audit_id, principal)
        if audit["operator_id"] != principal.id:
            raise PolicyDenied("Only the assigned operator can change this audit", 403)
        station = next((item for item in audit["checklist"]["stations"] if item["id"] == station_id), None)
        if station is None:
            raise PolicyDenied("Station not found", 404)
        attempts = audit["observations"].get(station_id, [])
        if any(item["id"] == str(body.id) for item in attempts):
            return audit
        if audit["status"] != "draft" or audit["revision"] != body.revision:
            raise PolicyDenied("This draft changed or was already submitted", 409)

        value = body.observation
        if station["kind"] == "temperature":
            if type(value) is bool or not -60 <= value <= 80:
                raise PolicyDenied("Enter the displayed temperature in °C", 422)
            passed = station["min_c"] <= value <= station["max_c"]
        else:
            if type(value) is not bool:
                raise PolicyDenied("Confirm whether the station meets the published check", 422)
            passed = value
        digest = ctx.evidence.put(request, normalize_evidence_jpeg(body.jpeg))
        attempt = {"id": str(body.id), "evidence": digest, "captured_at": now(),
                   "observation": value, "note": body.note, "result": "passed" if passed else "failed"}
        observations = {**audit["observations"], station_id: [*attempts, attempt]}
        return commit(request, audit, {"observations": observations}, body.revision)

    @ctx.router.post("/audits/{audit_id}/submit")
    def submit(request: Request, audit_id: UUID, body: Change):
        principal = require(request, OPERATE)
        audit = read_audit(request, audit_id, principal)
        if audit["operator_id"] != principal.id:
            raise PolicyDenied("Only the assigned operator can submit this audit", 403)
        if audit["status"] == "submitted":
            return audit
        if len(audit["observations"]) != len(STATIONS):
            raise PolicyDenied("Capture evidence at all five stations before submitting", 409)
        return commit(request, audit, {"status": "submitted", "submitted_at": now()}, body.revision)

    @ctx.router.put("/audits/{audit_id}/reviews/{station_id}")
    def review(request: Request, audit_id: UUID, station_id: str, body: Review):
        principal = require(request, REVIEW)
        audit = read_audit(request, audit_id, principal)
        attempts = audit["observations"].get(station_id, [])
        if audit["status"] != "submitted" or not attempts or attempts[-1]["result"] != "failed":
            raise PolicyDenied("Reviews require a submitted, failed station", 409)
        previous = audit["reviews"].get(station_id, [])
        if previous and all(previous[-1][key] == getattr(body, key) for key in ("status", "note")) \
                and previous[-1]["reviewer"]["id"] == principal.id:
            return audit
        entry = {"status": body.status, "note": body.note, "reviewed_at": now(), "reviewer": actor(principal)}
        return commit(request, audit, {"reviews": {**audit["reviews"], station_id: [*previous, entry]}}, body.revision)

    @ctx.router.get("/audits/{audit_id}/evidence/{digest}")
    def evidence(request: Request, audit_id: UUID, digest: str):
        principal = ctx.principal(request)
        audit = read_audit(request, audit_id, require(request, REVIEW if principal.has(REVIEW) else OPERATE))
        if not any(item["evidence"] == digest for items in audit["observations"].values() for item in items):
            raise PolicyDenied("Evidence not found", 404)
        data = ctx.evidence.get(request, digest)
        if data is None:
            raise PolicyDenied("Evidence not found", 404)
        return Response(data, media_type="image/jpeg", headers=NO_CACHE)

    @ctx.router.get("/audits/{audit_id}/export")
    def export(request: Request, audit_id: UUID):
        audit = read_audit(request, audit_id, require(request, REVIEW))
        if audit["status"] != "submitted":
            raise PolicyDenied("Submit the audit before exporting it", 409)
        output = BytesIO()
        with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("audit.json", json.dumps(audit, ensure_ascii=False, indent=2))
            for digest in {item["evidence"] for items in audit["observations"].values() for item in items}:
                data = ctx.evidence.get(request, digest)
                if data is None:
                    raise PolicyDenied("An evidence image is unavailable. Retry before exporting.", 409)
                archive.writestr(f"evidence/{digest}.jpg", data)
        return Response(output.getvalue(), media_type="application/zip",
                        headers={**NO_CACHE, "Content-Disposition": f'attachment; filename="qsr-{audit_id}.zip"'})
