# RAG-VR-AI endpoint architecture and enterprise roadmap

Baseline: Git commit `9909cac`. The inventory also includes the proxy corrections made during this review.

[Endpoint inventory](endpoint-inventory.csv) contains 211 HTTP/WebSocket route declarations, five manifest alias prefixes, 44 Vercel rewrites across both configurations, four framework documentation routes and one static fallback. Each row lists its handler or target and source. Aliases and rewrites are separate rows rather than duplicate backend handlers. The inventory comes from static source analysis. Module loading, entitlement, deployment configuration and built assets affect reachability. The CSV does not enumerate every static asset or every operation carried inside an RPC endpoint.

## Request architecture

```mermaid
flowchart LR
    WEB["Web apps and Admin"]
    XR["Quest / WebXR"]
    DAK["Ray-Ban Meta → Expo Android companion"]
    EXT["SDK consumers and MCP clients"]
    ENTRY["FastAPI entry points"]
    POLICY["Identity → tenant context → module and membership checks"]
    ADMIN["Control plane: organisations, users, entitlements and audit"]
    RAG["Knowledge plane: upload, indexing, retrieval and citations"]
    PACKS["Product packs: receiving, audit, training and sector workflows"]
    AI["AI gateway: provider routing, policy and usage"]
    DATA[("Postgres / pgvector, files and optional blob backends")]
    WEB --> ENTRY
    XR --> ENTRY
    DAK --> ENTRY
    EXT --> ENTRY
    ENTRY --> POLICY
    POLICY --> ADMIN
    POLICY --> RAG
    POLICY --> PACKS
    PACKS --> RAG
    PACKS --> AI
    RAG --> AI
    ADMIN --> DATA
    RAG --> DATA
    PACKS --> DATA
```

## Endpoint families

| Surface | Endpoint families | Responsibility |
| --- | --- | --- |
| Platform administration | `/admin`, `/api/admin/*`, `/api/core/*` | Platform users, organisations, API keys, product enablement and removal, configuration, limits, usage, events and audit |
| Organisation administration | `/api/organizations/{org}/*`, `/api/my-products` | Member assignments and explicit document sharing within an organisation |
| Product knowledge | `/product-library`, `/api/products/{product}/documents*` | Product member document list and page reads |
| Versioned knowledge and device API | `/api/v1/health`, `/api/v1/documents*`, `/api/v1/search`, `/api/v1/ask*`, `/api/v1/scan`, `/api/v1/agent/*` | Search, grounded answers, photo input, streaming and agent approvals |
| Product APIs | `/api/v1/packs/{id}/*` and manifest aliases | Cold-Chain Receiving, QSR Opening, VR Safety Simulator, warehouse QC, healthcare SOP and industrial field operations |
| Shared capabilities | Legacy API routes for assistant, calendar sync, connectors, expert, meetings, navigation, sessions and vision | Reusable capabilities with compatibility paths for existing clients |
| MCP | `/mcp` | JSON-RPC tool discovery and invocation. Core tools list and search documents, read text or page images, and answer questions. Enabled packs can register additional tools |
| Browser and operational routes | Product dashboards, capture pages, theme assets, framework docs, health and legacy utilities | UI delivery and operational access. Keep exposure rules explicit at the production edge |

Cold-chain is the reference product. The receiving browser or Android companion sends evidence to the cold-chain pack. Optional vision extracts candidate fields. An operator verifies uncertain observations, and pack logic records the inspection, logger evidence and any QA disposition. Offline outcomes are provisional until sync. Test real hardware and each supported logger payload before promising a deployment.

## Enterprise product plan

Keep Core as a modular monolith with clearly versioned product contracts. Give each product its own UI, roles and release acceptance criteria. Use the Admin panel to assign products to organisations and govern their AI and data access. Extract a service only when a measured scaling, residency or ownership need warrants it.

| Priority | Deliverable | Release evidence |
| --- | --- | --- |
| P0 | Document one authorisation matrix for platform admins, organisation admins, members, service keys and devices. Review browser, native, SDK and MCP paths against the matrix. Add database row policies as defence in depth and tenant-aware blob access. | Two-tenant negative tests cover lists, direct IDs, shared documents, revisions, evidence, exports, retrieval and disabled packs |
| P0 | Establish enterprise identity with OIDC/SAML, MFA through the identity provider, short-lived scoped credentials and a controlled provisioning lifecycle. Separate platform and organisation administration. | Provision, remove and rotate test identities and verify revocation across workers |
| P0 | Define data and evidence policies per organisation and product. Include approved providers and regions, AI budgets, retention, deletion, audit retention and export. Treat AI readings as advisory and preserve operator confirmation for consequential outcomes. | Audit and policy enforcement agree across devices, retries, offline sync and alternate API paths |
| P1 | Publish versioned OpenAPI and MCP tool contracts. Keep legacy routes in a compatibility catalog and check contract changes in CI. | Consumer contracts pass against production-equivalent builds and versioned SDKs |
| P1 | Move indexing and other long-running work behind durable jobs. Add correlation IDs, metrics and traces by tenant, product and request, with secrets and payloads excluded from logs. | Load and failure drills demonstrate agreed latency, throughput, retry and recovery targets |
| P1 | Standardise staging and production releases around immutable images. Add dependency scanning, explicit smoke gates and tested backup restoration and rollback. | A staged migration, rollback and restore meet agreed RPO and RTO |
| P2 | Validate hardware in the field. Define supported Android and DAK versions, device and logger compatibility, offline behaviour, and evidence quality thresholds. | A pilot follows capture through QA export on physical hardware with poor connectivity and replays |

## Code corrections from this review

- API key activity and revocation now use atomic compare-and-write. A stale activity update can no longer restore a revoked record.
- Removed a duplicate SDK image-reader definition. Python already used the later, keyword-based implementation, which is the one the cold-chain pack calls.
- Both Vercel configurations now forward the Admin panel's product library link to the existing FastAPI route.

## Review boundaries

This was a source and configuration review. It did not validate a live deployment, account provisioning, physical devices, data recovery or regulatory compliance. Establish those as separate acceptance gates. No infrastructure settings or customer data were changed.

## Access and release controls

| Identity | Tenant boundary | Intended authority |
| --- | --- | --- |
| Platform administrator | Explicitly selected organisation | Provision organisations, enable products, configure routing and evidence policies, appoint organisation administrators |
| Organisation administrator | Own organisation | Manage members, enabled product assignments and document shares. Appointing administrators requires platform authority |
| Product member | Membership in enabled product | Use assigned roles. Read owner or explicitly shared documents subject to document groups |
| Product service or device key | Issuing organisation and named product scopes | Perform scoped operations until revocation or expiry. Acquisition of a key alone grants no user group membership |
| External MCP caller | Resolved caller and enabled tools | Use the listed tools subject to their own document and AI permissions. MCP needs its own isolation acceptance coverage |

New product keys issued through Admin default to 24 hours. The key form accepts 1 to 2160 hours. The API accepts optional integer `ttl_seconds` from 1 to 7776000. Existing keys retain their recorded expiry or their previous non-expiring behaviour. Provision a replacement, update the device, and revoke the old key to rotate it.

Set `ai.allowed_destinations` to a JSON array of exact gateway base URLs, without trailing slashes. The gateway checks the resolved destination for primary and fallback providers. A product can further restrict its organisation's list. An endpoint allowlist controls routing; procurement must separately verify the provider's residency and retention commitments.

The partner HTTP contract is in `docs/api/openapi-v1.yaml`. The core MCP input contract is in `docs/api/mcp-core-v1.json` and pytest detects changes to its tool names and input schemas. Pack tools remain conditional on the manifest and organisation entitlements. The dependency-audit workflow reports Python runtime vulnerabilities and high-severity production npm findings.

The Android build targets API 31 or newer and pins the DAK camera, core and speech dependencies to 1.1.0. The field acceptance record is in `companion/expo/FIELD-ACCEPTANCE.md`. These build settings do not establish device compatibility.

Outstanding release evidence includes an actual identity provider and MFA lifecycle test, database row policies exercised under a restricted runtime role, retention and deletion across storage and backups, multi-worker indexing recovery, production restore and rollback measurements, and physical pilot results.

### Implementation and verification status

New uploads for named organisations store originals, rendered pages, figures and revision images under the tenant object prefix. Legacy manifests keep their existing locations. Application permission checks still govern downloads. Token authentication re-reads the matched user record so that another worker sees membership changes and deletions on its next request.

The staged PostgreSQL policies cover the event journal and key-value records. A disposable PostgreSQL 13 drill with those two tables verified restricted-role read and write isolation, transaction cleanup, and restoration of data and policy from a logical backup. The pgvector workflow separately exercises the full schema on PostgreSQL 16. Chunk replacement now locks the parent document and commits the new set atomically.

Slow and failed request logs use the matched route template, request ID and resolved tenant when available. Request handlers can read the correlation ID from request state. The two exact-score search checks run against a fresh seed corpus in CI.

Release work still open includes federation and MFA with an approved identity provider, full document database policies, per-product retention and backup deletion, durable indexing across hosts, distributed monitoring and load evidence, production promotion and rollback, and the physical cold-chain pilot. The disposable SQL restore does not measure production recovery objectives.

### Enterprise sign-in decision

Use Microsoft Entra External ID as the first managed provider for customer sign-in. Use a company-owned staging tenant and separate registrations for the Android companion, web client and RAG API. The web and Android clients use authorization code with PKCE. Require MFA for privileged users and exercise it during the staging pilot.

Configure the API with the staging issuer and API audience from the actual registrations. Verify the access token locally against the issuer's published signing keys, including its signature, issuer, audience and validity period. Bind the verified issuer and stable subject to an explicitly provisioned application member. Resolve organisation, product roles and document sharing in the existing Core on each request. A fresh sign-in with no membership grants no customer data access.

The release gate is a two-organisation sign-in exercise covering admin MFA, unassigned users, wrong-audience tokens, member removal and explicitly shared documents. Production enablement requires a company-owned tenant and successful staging results.
