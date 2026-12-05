# Security overview for client IT

**Storage.** The backend can run with local application storage or PostgreSQL-backed metadata and records. The evidence blob interface supports local storage, S3 and Azure. The deployed database, object store, regions, backup encryption and recovery window are tenant rollout decisions. TODO for the team to record actual settings for each client.

**AI processing.** The server supports configuration for Groq, xAI, Amazon Bedrock and Azure AI Foundry. When a workflow calls AI, it can send the question and retrieved document excerpts to the selected service. Vision and speech workflows can send images or audio to a configured provider. Confirm enabled features, provider policies and data processing terms during pilot setup.

**Photos.** Face blur is on by default in the WebXR settings for supported capture flows. Confirm what each native capture or pack does independently. Where evidence storage is enabled, pack captures may be retained for review. Use synthetic evidence until the client approves capture and handling rules.

**Access.** The backend uses organisation boundaries, product scopes, member credentials, and scoped service keys. Documents can be assigned to one product and explicitly shared with other authorised products. Administrative and product controls are scoped through the backend. Verify staged PostgreSQL RLS using the restricted runtime role before release sign-off.

**Limits and traceability.** The backend rate-limits requests and applies AI budgets. Administrative and workflow actions produce audit records. Retention tooling supports an explicit policy with dry-run, holds and guarded deletion of managed local evidence, audit records and backup files. Object-store expiry requires provider lifecycle configuration. TODO for the team to approve retention periods, legal holds and evidence deletion procedures.

[Architecture review](../../architecture/enterprise-review.md) · [Retention runbook](../../deploy/retention.md) · [UI/UX audit](../../UI_UX_QA_AUDIT_REPORT.md)
