"""Progress and retry history for a purchase order's receiving run."""
from uuid import uuid4


def get_session_summary(order):
    session = order.get("receiving_session")
    if session is None:
        return None
    sequence = order.get("pallet_sequence") or sorted(order["pallets"])
    pending = [pallet_id for pallet_id in sequence if order["pallets"][pallet_id]["status"] == "pending"]
    active = pending[0] if pending else None
    passed = sum(pallet["status"] == "accepted" for pallet in order["pallets"].values())
    return {
        **session, "total": len(sequence), "pending": len(pending), "passed": passed,
        "quarantined": len(sequence) - len(pending) - passed,
        "retries": sum(pallet.get("retry_count", 0) for pallet in order["pallets"].values()),
        "active_pallet_id": active, "pallet_index": sequence.index(active) + 1 if active else None,
        "complete": active is None,
    }


def start_session(warehouse_zone, started_by, started_at):
    return {"id": str(uuid4()), "warehouse_zone": warehouse_zone,
            "started_by": started_by, "started_at": started_at}
