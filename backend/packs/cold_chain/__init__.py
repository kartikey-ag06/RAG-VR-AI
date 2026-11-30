"""Purchase orders, pallet inspections and QA disposition for Cold-Chain Receiving."""
import csv
import json
import re
from datetime import date, datetime, timezone
from io import StringIO
from tempfile import SpooledTemporaryFile
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zipfile import ZIP_STORED, ZipFile

from fastapi import Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from core.sdk import PolicyDenied, normalize_evidence_jpeg

RECEIVE = "cold_chain:receive"
REVIEW = "cold_chain:review"
PUBLISH = "cold_chain:publish"
NO_CACHE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
Code = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/ -]*$")]
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/ -]{0,79}")
PALLET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Rule(Payload):
    sku: Code
    source: str = Field(min_length=1, max_length=240)
    min_c: FiniteFloat = Field(ge=-100, le=50)
    max_c: FiniteFloat = Field(ge=-100, le=50)
    shelf_days: int = Field(ge=0, le=3650)
    expected_version: UUID | None = None

    @model_validator(mode="after")
    def validate_range(self):
        if self.min_c > self.max_c:
            raise ValueError("Minimum temperature must be at or below the maximum")
        return self


class OrderImport(Payload):
    number: Code
    site: str = Field(min_length=1, max_length=120)
    csv_text: str = Field(min_length=1, max_length=80_000)


class Inspection(Payload):
    id: UUID
    revision: int = Field(ge=0)
    lot: Code | None = None
    expires_on: date | None = None
    temperature_c: FiniteFloat | None = Field(default=None, ge=-100, le=80, strict=True)
    indicator: Literal["clear", "tripped", "unreadable"]
    jpeg: str = Field(min_length=1, max_length=700_000)
    note: str = Field(default="", max_length=500)


class Disposition(Payload):
    id: UUID
    revision: int = Field(ge=0)
    decision: Literal["release", "reject"]
    reason: str = Field(min_length=1, max_length=500)


def parse_pallets(text):
    try:
        reader = csv.DictReader(StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
        fields = reader.fieldnames or []
        if set(fields) not in ({"pallet_id", "sku"}, {"pallet_id", "sku", "expected_lot"}) or len(set(fields)) != len(fields):
            raise PolicyDenied("Use CSV headers pallet_id,sku and optionally expected_lot", 422)
        pallets = {}
        for row in reader:
            values = [(row.get(key) or "").strip() for key in ("pallet_id", "sku", "expected_lot")]
            pallet_id, sku, expected_lot = values
            if (None in row or any(row[key] is None for key in fields) or not PALLET_ID.fullmatch(pallet_id)
                    or not CODE.fullmatch(sku) or (expected_lot and not CODE.fullmatch(expected_lot))):
                raise PolicyDenied(f"Invalid pallet, SKU or lot on CSV line {reader.line_num}", 422)
            pallet_id = pallet_id.upper()
            if pallet_id in pallets:
                raise PolicyDenied(f"Duplicate pallet ID on CSV line {reader.line_num}", 422)
            pallets[pallet_id] = {"id": pallet_id, "sku": sku.upper(), "expected_lot": expected_lot or None}
        if not pallets:
            raise PolicyDenied("Supply at least one pallet", 422)
        return pallets
    except csv.Error as exc:
        raise PolicyDenied("Invalid purchase-order CSV", 422) from exc


def hold_reasons(body, pallet, rule, received_on):
    reasons = []
    if body.lot is None:
        reasons.append("Lot number could not be verified")
    elif pallet["expected_lot"] and body.lot.upper() != pallet["expected_lot"].upper():
        reasons.append("Lot number differs from the purchase order")

    if body.expires_on is None:
        reasons.append("Expiry date could not be verified")
    elif (body.expires_on - received_on).days < rule["shelf_days"]:
        reasons.append("Remaining shelf life is below the published minimum")

    if body.temperature_c is None:
        reasons.append("Temperature could not be verified")
    elif not rule["min_c"] <= body.temperature_c <= rule["max_c"]:
        reasons.append("Temperature is outside the published range")

    if body.indicator == "tripped":
        reasons.append("Temperature indicator shows an excursion")
    elif body.indicator == "unreadable":
        reasons.append("Temperature indicator could not be verified")
    return reasons


def actor(principal):
    return {"id": principal.id, "name": principal.name or principal.id}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stream_archive(output):
    with output:
        while chunk := output.read(65_536):
            yield chunk


def register(ctx):
    def access(request, *scopes):
        principal = ctx.principal(request)
        if principal.kind != "service" or not request.headers.get("authorization", "").startswith("Bearer vrk_"):
            raise PolicyDenied("Sign in with a Cold-Chain access key", 401)
        allowed = next((scope for scope in scopes if principal.has(scope)), None)
        if allowed is None:
            raise PolicyDenied("This credential does not have the required Cold-Chain role", 403)
        return ctx.require(request, allowed)

    def order_of(request, order_id):
        order = ctx.kv.get(request, "order", str(order_id))
        if order is None:
            raise PolicyDenied("Purchase order not found", 404)
        return order

    def pallet_of(order, pallet_id):
        pallet = order["pallets"].get(pallet_id.upper())
        if pallet is None:
            raise PolicyDenied("Pallet not found on this purchase order", 404)
        return pallet

    def save_pallet(request, order, pallet):
        updated = {**order, "revision": order["revision"] + 1,
                   "pallets": {**order["pallets"], pallet["id"]: pallet}}
        if not ctx.kv.compare_put(request, "order", order["id"], order, updated):
            raise PolicyDenied("The purchase order changed. Reload and try again.", 409)
        return updated

    @ctx.router.get("/session")
    def session(request: Request):
        principal = access(request, RECEIVE, REVIEW, PUBLISH)
        return {"actor": actor(principal), "scopes": [s for s in (RECEIVE, REVIEW, PUBLISH) if principal.has(s)]}

    @ctx.router.get("/rules")
    def rules(request: Request):
        access(request, PUBLISH)
        return {"rules": sorted(ctx.kv.list(request, "rule", limit=1000), key=lambda item: item["sku"])}

    @ctx.router.put("/rules")
    def publish(request: Request, body: Rule):
        principal = access(request, PUBLISH)
        sku = body.sku.upper()
        previous = ctx.kv.get(request, "rule", sku)
        expected = str(body.expected_version) if body.expected_version else None
        if expected != (previous["version"] if previous else None):
            raise PolicyDenied("The rule changed. Reload it before publishing.", 409)
        rule = {
            **body.model_dump(exclude={"expected_version"}), "sku": sku,
            "version": str(uuid4()), "previous_version": expected,
            "published_at": timestamp(), "published_by": actor(principal),
        }
        if not ctx.kv.compare_put(request, "rule", sku, previous, rule):
            raise PolicyDenied("The rule changed. Reload it before publishing.", 409)
        return rule

    @ctx.router.post("/orders")
    def import_order(request: Request, body: OrderImport):
        principal = access(request, RECEIVE)
        number = body.number.upper()
        order_id = str(uuid5(NAMESPACE_URL, f"vr-rag:cold-chain:{number}"))
        pallets = parse_pallets(body.csv_text)
        previous = ctx.kv.get(request, "order", order_id)
        if previous is None:
            sku_rules = {sku: ctx.kv.get(request, "rule", sku) for sku in {row["sku"] for row in pallets.values()}}
            missing = sorted(sku for sku, rule in sku_rules.items() if rule is None)
            if missing:
                raise PolicyDenied("Publish receiving rules for: " + ", ".join(missing), 422)
            for pallet in pallets.values():
                pallet.update(status="pending", inspection=None, disposition=None)
            order = {
                "id": order_id, "number": number, "site": body.site, "revision": 0,
                "imported_at": timestamp(), "imported_by": actor(principal), "pallets": pallets, "rules": sku_rules,
            }
            if ctx.kv.compare_put(request, "order", order_id, None, order):
                return order
            previous = order_of(request, order_id)

        if previous["site"] == body.site and {
            key: (row["sku"], row["expected_lot"]) for key, row in previous["pallets"].items()
        } == {key: (row["sku"], row["expected_lot"]) for key, row in pallets.items()}:
            return previous
        raise PolicyDenied("This PO already exists with a different site or pallet manifest", 409)

    @ctx.router.get("/orders")
    def list_orders(request: Request, holds_only: bool = False):
        access(request, *((REVIEW,) if holds_only else (RECEIVE, REVIEW)))
        results = []
        for order in ctx.kv.list(request, "order", limit=1000):
            counts = dict.fromkeys(("pending", "accepted", "hold", "released", "rejected"), 0)
            for pallet in order["pallets"].values():
                counts[pallet["status"]] += 1
            if not holds_only or counts["hold"]:
                results.append({key: order[key] for key in ("id", "number", "site", "imported_at")} | {"counts": counts})
        return {"orders": results}

    @ctx.router.get("/orders/{order_id}")
    def get_order(request: Request, order_id: UUID):
        access(request, RECEIVE, REVIEW)
        return order_of(request, order_id)

    @ctx.router.put("/orders/{order_id}/pallets/{pallet_id}/inspect")
    def inspect(request: Request, order_id: UUID, pallet_id: str, body: Inspection):
        principal = access(request, RECEIVE)
        order = order_of(request, order_id)
        pallet = pallet_of(order, pallet_id)
        if pallet["inspection"] and pallet["inspection"]["id"] == str(body.id) \
                and pallet["inspection"]["by"]["id"] == principal.id:
            return order
        if pallet["status"] != "pending" or order["revision"] != body.revision:
            raise PolicyDenied("The pallet was inspected or the purchase order changed. Reload it.", 409)
        received = datetime.now(timezone.utc)
        rule = order["rules"][pallet["sku"]]
        reasons = hold_reasons(body, pallet, rule, received.date())
        evidence = ctx.evidence.put(request, normalize_evidence_jpeg(body.jpeg))
        inspection = {
            **body.model_dump(mode="json", exclude={"jpeg", "revision"}), "by": actor(principal),
            "at": received.isoformat(timespec="seconds"), "rule_version": rule["version"],
            "evidence": evidence, "hold_reasons": reasons,
        }
        return save_pallet(request, order, {**pallet, "inspection": inspection, "status": "hold" if reasons else "accepted"})

    @ctx.router.put("/orders/{order_id}/pallets/{pallet_id}/review")
    def review(request: Request, order_id: UUID, pallet_id: str, body: Disposition):
        principal = access(request, REVIEW)
        order = order_of(request, order_id)
        pallet = pallet_of(order, pallet_id)
        previous = pallet["disposition"]
        if previous and previous["id"] == str(body.id) and previous["by"]["id"] == principal.id:
            return order
        if pallet["status"] != "hold" or order["revision"] != body.revision:
            raise PolicyDenied("Only a currently held pallet can be reviewed. Reload the purchase order.", 409)
        disposition = {
            **body.model_dump(mode="json", exclude={"revision"}), "by": actor(principal), "at": timestamp(),
        }
        return save_pallet(request, order, {**pallet, "disposition": disposition,
                                          "status": "released" if body.decision == "release" else "rejected"})

    @ctx.router.get("/orders/{order_id}/evidence/{digest}")
    def evidence(request: Request, order_id: UUID, digest: str):
        access(request, RECEIVE, REVIEW)
        order = order_of(request, order_id)
        if not any(pallet["inspection"] and pallet["inspection"]["evidence"] == digest
                   for pallet in order["pallets"].values()):
            raise PolicyDenied("Evidence not found", 404)
        data = ctx.evidence.get(request, digest)
        if data is None:
            raise PolicyDenied("Evidence not found", 404)
        return Response(data, media_type="image/jpeg", headers=NO_CACHE)

    @ctx.router.get("/orders/{order_id}/export")
    def export(request: Request, order_id: UUID):
        access(request, REVIEW)
        order = order_of(request, order_id)
        output = SpooledTemporaryFile(max_size=4 * 1024 * 1024)
        try:
            with ZipFile(output, "w", compression=ZIP_STORED) as archive:
                archive.writestr("receiving.json", json.dumps(order, ensure_ascii=False, indent=2))
                for digest in {pallet["inspection"]["evidence"] for pallet in order["pallets"].values()
                               if pallet["inspection"]}:
                    data = ctx.evidence.get(request, digest)
                    if data is None:
                        raise PolicyDenied("An evidence image is unavailable. Retry before exporting.", 409)
                    archive.writestr(f"evidence/{digest}.jpg", data)
            output.seek(0)
        except Exception:
            output.close()
            raise
        return StreamingResponse(stream_archive(output), media_type="application/zip",
                                 headers={**NO_CACHE, "Content-Disposition": f'attachment; filename="cold-chain-{order_id}.zip"'})
