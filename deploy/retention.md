# Evidence, audit and backup retention

The retention command starts in dry-run mode and reports counts. A policy is an explicit allowlist of organisations and products. An omitted scope has no automatic expiry. Use approved retention periods and record the approval before enabling deletion.

```json
{
  "tenants": {
    "example-pilot": {
      "audit_days": 365,
      "products": {"cold_chain": 90}
    },
    "held-pilot": {"hold": true}
  },
  "backup_days": 30,
  "backup_holds": ["snapshot-held.dump.age"]
}
```

- Evidence expires by current file modification time. A capture that reuses the same content address refreshes the file. The job retains receipt records and evidence digests. A download or export that requires an expired image can report that evidence is unavailable.
- Audit entries expire by recorded timestamp for the named organisation. A tenant hold stops both evidence and audit expiry.
- Backups expire by file modification time in a dedicated directory. The command skips held files and keeps the newest managed archive. Use a directory that contains only completed archives, validate recovery separately, and apply holds to every shared backup containing data under hold. Managed extensions are `.dump`, `.dump.age`, and `.dump.dpapi`.

Run a preview with the backend's existing data configuration.

```bash
python backend/retention.py --policy /etc/ragvr/retention.json --backup-dir /srv/ragvr-backups
```

Schedule the same command with `--apply` in the host scheduler after reviewing the counts. Use a single non-overlapping job in the approved maintenance window. Pause writers to local JSON, evidence and backup directories while it runs. Use the same backend data mount and database configuration as the application. Capture the job's exit status and counts. A successful rerun should report zero once all expired items have been removed. Keep the policy file writable only by operators, and remove `--apply` from the schedule to pause deletion.

For example, add this command to a host scheduler that already guarantees the maintenance window. The paths are deployment-specific.

```cron
15 3 * * * flock -n /run/lock/ragvr-retention.lock /srv/ragvr/.venv/bin/python /srv/ragvr/backend/retention.py --policy /etc/ragvr/retention.json --backup-dir /srv/ragvr-backups --apply
```

This job handles the local evidence backend and explicitly managed backup files. Configure and verify separate lifecycle controls for S3 or Azure evidence, object versions and snapshots, and managed database point-in-time recovery. Those stores have their own retention and hold controls. Never assume file expiry removes copies from those systems.

