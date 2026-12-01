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
