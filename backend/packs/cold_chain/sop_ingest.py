"""Validate expected pallets and bind approved SKU rules to the Core document index."""
import csv
from io import StringIO
from pathlib import Path

from pydantic import ValidationError

from core.sdk import PolicyDenied

from .schemas import ExpectedPallet, ReceivingSOPRule

MAX_SOP_BYTES = 20 * 1024 * 1024


def ingest_pdf(documents, request, filename, data):
    name = Path(filename or "").name
    if Path(name).suffix.lower() != ".pdf" or not data.startswith(b"%PDF-"):
        raise PolicyDenied("Choose a valid SOP PDF", 422)
    if len(data) > MAX_SOP_BYTES:
        raise PolicyDenied("Choose an SOP PDF up to 20 MB", 422)
    try:
        return documents.add(request, name, data)
    except ValueError as exc:
        raise PolicyDenied(str(exc), 422) from exc


def approved_source(documents, request, rule):
    doc = documents.get(request, rule.sop_uid)
    if doc is None or doc["status"] != "ready" or doc["type"] != "PDF":
        raise PolicyDenied("Choose an indexed SOP PDF visible to this organisation", 422)
    if rule.sop_page > doc["pages"]:
        raise PolicyDenied("The selected SOP page does not exist", 422)
    text = documents.page_text(request, rule.sop_uid, rule.sop_page)
    excerpt = " ".join(rule.sop_excerpt.split())
    if not text or excerpt not in " ".join(text.split()):
        raise PolicyDenied("The approved excerpt must match text on the selected SOP page", 422)
    if " ".join(rule.sop_clause_id.split()) not in excerpt:
        raise PolicyDenied("Include the SOP clause identifier in the approved excerpt", 422)
    return {"sop_title": doc["title"], "sop_excerpt": excerpt}


def draft_rules(text, *, uid, page, title):
    """Extract complete, labelled SKU blocks from indexed PDF text as reviewable drafts."""
    labels = {
        "sku": "sku", "product": "product_name", "product name": "product_name", "gtin": "gtin",
        "min c": "min_c", "max c": "max_c", "shelf days": "shelf_days",
        "passing strip": "strip_pass_state", "assigned bay": "assigned_bay",
        "quarantine zone": "quarantine_zone", "clause": "sop_clause_id",
    }
    drafts = []
    row = {}

    def finish():
        if "sku" not in row or "strip_pass_state" not in row or None in row.values():
            return
        try:
            validated = ReceivingSOPRule.model_validate({
                **row, "sop_uid": uid, "sop_page": page, "source": title,
            })
        except ValidationError:
            return
        drafts.append(validated.model_dump(mode="json", exclude={"expected_version"}))

    for line in text.splitlines():
        label, separator, value = " ".join(line.split()).partition(":")
        field = labels.get(label.casefold())
        if not separator or not field:
            continue
        if field == "sku":
            finish()
            if len(drafts) >= 50:
                return drafts
            row = {}
        if "sku" not in row and field != "sku":
            continue
        value = value.strip()
        if field in row:
            # Leave ambiguous repeated fields for manual entry.
            row[field] = None
            continue
        row[field] = value.upper() if field == "strip_pass_state" else value
        if field == "sop_clause_id":
            row["sop_excerpt"] = " ".join(line.split())
    finish()
    return drafts


def _csv_manifest(text):
    try:
        reader = csv.DictReader(StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
        fields = reader.fieldnames or []
        allowed = ({"pallet_id", "sku"}, {"pallet_id", "sku", "expected_lot"})
        if set(fields) not in allowed or len(set(fields)) != len(fields):
            raise PolicyDenied("Use CSV headers pallet_id,sku and optionally expected_lot", 422)
        for row in reader:
            if None in row or any(row[key] is None for key in fields):
                raise PolicyDenied(f"Incomplete pallet on CSV line {reader.line_num}", 422)
            try:
                yield ExpectedPallet.model_validate({
                    "pallet_id": row["pallet_id"], "sku": row["sku"],
                    "expected_lot": (row.get("expected_lot") or "").strip() or None,
                })
            except ValidationError as exc:
                raise PolicyDenied(f"Invalid pallet, SKU or lot on CSV line {reader.line_num}", 422) from exc
    except csv.Error as exc:
        raise PolicyDenied("Invalid purchase-order CSV", 422) from exc


def parse_pallets(body):
    rows = _csv_manifest(body.csv_text) if body.csv_text is not None else body.pallets
    pallets = {}
    for row in rows:
        pallet_id = row.pallet_id.upper()
        if pallet_id in pallets:
            raise PolicyDenied(f"Duplicate pallet ID: {pallet_id}", 422)
        pallets[pallet_id] = {"id": pallet_id, "sku": row.sku.upper(), "expected_lot": row.expected_lot}
    if not pallets:
        raise PolicyDenied("Supply at least one pallet", 422)
    return pallets
