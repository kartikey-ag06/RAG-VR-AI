"""Opt-in retention for local evidence, audit records and managed backup files."""
import argparse
import json
import os
import re
import stat
import time
from pathlib import Path

from core.data.tenancy import TENANT_ID_RE

PRODUCT = re.compile(r"[a-z][a-z0-9_]{2,39}")
EVIDENCE = re.compile(r"[a-f0-9]{64}\.jpg")
BACKUP = re.compile(r"[a-zA-Z0-9_-]+\.(?:dump|dump\.dpapi|dump\.age)")


def days(value):
    if type(value) is not int or not 1 <= value <= 36500:
        raise ValueError("Retention days must be a positive integer")
    return value * 86400


def eligible(directory, pattern):
    if directory.is_symlink() or not directory.is_dir():
        return
    for path in directory.iterdir():
        if pattern.fullmatch(path.name):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield path, info


def remove_unchanged(path, recorded):
    try:
        current = path.lstat()
        if (current.st_ino, current.st_size, current.st_mtime_ns, current.st_mode) == (
                recorded.st_ino, recorded.st_size, recorded.st_mtime_ns, recorded.st_mode):
            path.unlink()
            return True
    except FileNotFoundError:
        pass
    return False


def sweep(policy, data_dir, kv, *, backup_dir=None, now=None, apply=False):
    now = time.time() if now is None else now
    result = dict(evidence=0, audit=0, backups=0)
    planned = []
    audit_cutoffs = {}
    if set(policy) - {"tenants", "backup_days", "backup_holds"}:
        raise ValueError("Unknown retention policy field")

    root = Path(data_dir) / "blobs" / "evidence"
    for tenant, settings in policy.get("tenants", {}).items():
        if not TENANT_ID_RE.fullmatch(tenant) or set(settings) - {"hold", "audit_days", "products"}:
            raise ValueError("Invalid tenant retention policy")
        if type(settings.get("hold", False)) is not bool:
            raise ValueError("hold must be boolean")
        audit_age = days(settings["audit_days"]) if "audit_days" in settings else None
        if audit_age and not settings.get("hold"):
            audit_cutoffs[tenant] = now - audit_age
        for product, evidence_days in settings.get("products", {}).items():
            if not PRODUCT.fullmatch(product):
                raise ValueError("Invalid product ID")
            cutoff = now - days(evidence_days)
            if settings.get("hold"):
                continue
            directory = root / tenant / product
            if any(p.is_symlink() for p in (root.parent, root, directory.parent, directory)):
                raise ValueError("Evidence path contains a symlink")
            planned.extend(("evidence", path, info) for path, info in eligible(directory, EVIDENCE)
                           if info.st_mtime < cutoff)

    if "backup_days" in policy:
        if backup_dir is None:
            raise ValueError("A dedicated backup directory is required")
        backup_dir = Path(backup_dir)
        if not backup_dir.is_absolute() or not backup_dir.is_dir() or backup_dir.resolve() != backup_dir:
            raise ValueError("Use an existing absolute backup directory with no symlinks")
        data_root = Path(data_dir).resolve()
        if backup_dir == data_root or backup_dir in data_root.parents or data_root in backup_dir.parents:
            raise ValueError("Backup directory and application data must be separate")
        cutoff = now - days(policy["backup_days"])
        holds = policy.get("backup_holds", [])
        if not isinstance(holds, list) or any(not isinstance(name, str) or not BACKUP.fullmatch(name) for name in holds):
            raise ValueError("Invalid backup hold filenames")
        backups = sorted(eligible(backup_dir, BACKUP), key=lambda item: (item[1].st_mtime_ns, item[0].name))
        # Keep at least one managed recovery file even if its retention window has elapsed.
        planned.extend(("backups", path, info) for path, info in backups[:-1]
                       if info.st_mtime < cutoff and path.name not in holds)

    if audit_cutoffs:
        for row in kv.kv_list("audit"):
            cutoff = audit_cutoffs.get(row.get("tenant_id"))
            timestamp = row.get("ts")
            if cutoff is not None and type(timestamp) in (float, int) and 0 < timestamp < cutoff:
                if apply:
                    kv.kv_delete("audit", row["id"])
                result["audit"] += 1

    for kind, path, info in planned:
        if not apply or remove_unchanged(path, info):
            result[kind] += 1
    return result


def main():
    from core.data import DB, LocalKV
    from core.kernel.settings import Settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    policy = json.loads(args.policy.read_text(encoding="utf-8"))
    if os.environ.get("VR_RAG_BLOB_BACKEND", "local").strip().lower() != "local":
        if any(settings.get("products") for settings in policy.get("tenants", {}).values()):
            parser.error("Evidence on object storage requires provider-managed lifecycle rules")
    settings = Settings.from_env(Path(__file__).resolve().parent.parent)
    url = os.environ.get("DATABASE_URL", "").strip()
    kv = (DB(url, restricted_runtime=os.getenv("VR_RAG_RESTRICTED_DB_RUNTIME") == "1")
          if url else LocalKV(settings.data_dir))
    print(json.dumps({"mode": "apply" if args.apply else "dry-run",
                      **sweep(policy, settings.data_dir, kv, backup_dir=args.backup_dir, apply=args.apply)}))


if __name__ == "__main__":
    main()

