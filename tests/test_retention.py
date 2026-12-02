"""Exercise deletion, dry-run, holds, isolation and backup recovery floor."""
import os

import pytest

from core.data import LocalKV
from retention import sweep


def test_retention_synthetic(tmp_path):
    data = tmp_path / "data"
    backups = tmp_path / "backups"
    backups.mkdir()
    kv = LocalKV(data)
    now = 2_000_000_000

    def file(path, age):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic")
        timestamp = now - age * 86400
        os.utime(path, (timestamp, timestamp))
        return path

    evidence = data / "blobs" / "evidence"
    old = file(evidence / "pilot-a" / "cold_chain" / (64 * "a" + ".jpg"), 40)
    young = file(evidence / "pilot-a" / "cold_chain" / (64 * "b" + ".jpg"), 1)
    different = file(evidence / "pilot-a" / "other_pack" / (64 * "a" + ".jpg"), 40)
    held = file(evidence / "pilot-b" / "cold_chain" / (64 * "a" + ".jpg"), 40)
    expired = file(backups / "expired.dump", 80)
    pinned = file(backups / "held.dump.age", 90)
    latest = file(backups / "latest.dump.dpapi", 50)
    unrelated = file(backups / "notes.txt", 80)
    records = {"expired": ("pilot-a", 40), "recent": ("pilot-a", 1),
               "held": ("pilot-b", 40), "outside": ("pilot-c", 40)}
    for name, (tenant, age) in records.items():
        kv.kv_put("audit", name, dict(id=name, tenant_id=tenant, ts=now - age * 86400))
    policy = {
        "tenants": {"pilot-a": {"audit_days": 30, "products": {"cold_chain": 30}},
                    "pilot-b": {"hold": True, "audit_days": 30, "products": {"cold_chain": 30}}},
        "backup_days": 30, "backup_holds": ["held.dump.age"],
    }

    def run(**options):
        return sweep(policy, data, kv, backup_dir=backups, now=now, **options)

    expected = dict(evidence=1, audit=1, backups=1)
    assert run() == expected
    assert old.exists() and expired.exists() and kv.kv_get("audit", "expired")
    assert run(apply=True) == expected
    assert not old.exists() and not expired.exists() and not kv.kv_get("audit", "expired")
    assert all(p.exists() for p in (young, different, held, pinned, latest, unrelated))
    assert {r["id"] for r in kv.kv_list("audit")} == {"recent", "held", "outside"}
    assert run(apply=True) == dict(evidence=0, audit=0, backups=0)


def test_retention_validates_before_deleting(tmp_path):
    kv = LocalKV(tmp_path)
    kv.kv_put("audit", "keep", dict(id="keep", tenant_id="pilot-a", ts=1))
    policy = {"tenants": {"pilot-a": {"audit_days": 1}, "pilot-b": {"products": {"cold_chain": 0}}}}
    with pytest.raises(ValueError):
        sweep(policy, tmp_path, kv, apply=True)
    assert kv.kv_get("audit", "keep")

