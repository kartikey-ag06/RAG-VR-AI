# Bulk member import

In Admin Centre, open **Organization access**, enter the target organisation ID, and select a UTF-8 CSV. Preview the file, correct any rows with errors, then confirm and download the credentials. The preview expires after 15 minutes. A confirmation can be used once.

```csv
name,role,products,groups,ttl_hours
Receiving pilot worker,member,cold_chain;qsr_opening,coolers;receiving,24
```

- **Roles** — Bulk import creates ordinary members only. Use `member` or `user`. Enter enabled product IDs separated by semicolons. These memberships enable document access subject to the existing sharing and group rules. Assign product workflow scopes and elevated roles through the existing individual member editor.
- **Groups** — Optional, case-sensitive, semicolon-separated names. The importer trims spaces and deduplicates exact matches. Use at most 20 names of at most 40 characters each.
- **Expiry** — Credentials expire after 24 hours by default. Set `ttl_hours` to a whole number from 1 to 720. Expiry preserves membership and assignments. Use the member ID and **Renew selected member credential** to issue a replacement and revoke the old credential immediately.
- **One-time delivery** — The download is returned with a no-store header. Store it securely and share only the intended row with each member. The server stores a credential hash, an expiry date, and audit events. If a download is lost, check the directory and renew the affected credentials. The status column shows any row that failed during creation.
- **Limits** — Up to 500 members and 256 KiB per CSV. Platform and delegated organisation administrators use the existing tenant authorization and upload rate limits. The preview receipt stores a digest and actor metadata for one-time confirmation.
