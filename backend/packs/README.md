# Sector packs

One folder per pack: `manifest.json` + `__init__.py` with `def register(ctx): ...`.
A pack imports **only** `core.sdk` (a test enforces this) and reaches the Core only through `ctx`.
Its URLs live under `/api/v1/packs/<id>/...`; admins switch it on or off per organisation at `/admin`.

Packs here: `industrial_field_ops` (ProcOps question heatmap + AI redline, machine tags, field reports - ADR 0007).
Working examples of every SDK feature: `tests/fixtures/packs/demo_pack`. Contract: `architecture/adr/0003`, `0006`.

A pack can use: `ctx.router`, `ctx.require`, `ctx.search`, `ctx.answer`, `ctx.llm` + `ctx.prompts`, `ctx.kv`,
`ctx.journal`, `ctx.documents`, `ctx.config`, `ctx.events`, `ctx.reports`, `ctx.mcp_tool`, `ctx.publish_function`
/ `ctx.call`, and `route_aliases` in its manifest to keep old URLs working.

## QSR opening audit pilot

1. In Admin Centre, create or select a pilot organisation, then enable QSR Franchise Opening Auditor in Packs.
2. Use the QSR section to create a separate publisher, store operator and HQ reviewer key for the selected organisation. Copy each key when it is shown.
3. Open the QSR workspace at /qsr-opening with the publisher key. Enter the pilot store, SOP reference and approved temperature range, then publish the five-station checklist.
4. Open the same workspace on a phone over HTTPS with the operator key. Capture a photo and record the observation for each station. Drafts can be reopened with the same key. If a save loses its connection, keep the page open and retry after reconnecting.
5. Sign in with the reviewer key to open a submitted audit, review a failed station, and download a ZIP containing audit.json and its JPEG evidence.

The pilot supports one store per organisation. The operator records observations from the live photo, including the chiller reading. The server applies the published limits and freezes the rule version on each audit. Configure persistent Core database and blob storage for deployments whose local disks are ephemeral.

## Cold-Chain Receiving pilot

1. In Admin Centre, select or create a pilot organisation and enable Cold-Chain Receiving. Issue separate Receiver, QA reviewer and SKU rule publisher keys.
2. Open /cold-chain as the publisher. Publish the approved temperature range, minimum remaining shelf life and SOP reference for each incoming SKU.
3. Open /cold-chain as the receiver. Import one purchase order with a UTF-8 CSV containing pallet_id and sku, with expected_lot optional. Use pallet IDs that contain letters, numbers, dots, underscores, colons or hyphens.
4. Open the purchase order and inspect each pallet over HTTPS. Capture a photo and record the lot, expiry, temperature and indicator status. Unverified values or failed checks cause a hold. The server uses the receipt's UTC date for the shelf-life comparison. Imported orders retain their SKU rules.
5. Open /cold-chain as QA. Review holds, record a release or rejection with a reason, and download receiving.json and its JPEG evidence in a ZIP.

Pilot users can see receiving records within their organisation. The capture flow uses manual observations and needs a connection to save. Use persistent database and blob storage for deployments whose disk is ephemeral.

## VR Safety Simulator pilot

1. Select the organisation in Admin Centre, enable VR Micro-RAG Safety Simulator under Packs, and create a trainer key and individual trainee keys.
2. At /safety-simulator, sign in as a trainer. Upload the organisation's approved PDF, DOCX or TXT SOP, then refresh the document list after the Core indexes it.
3. Configure the virtual LOTO scenario with five verified excerpts, page numbers and trainer feedback. Approve and publish the scenario, then select a trainee to assign that version.
4. Sign in as that trainee and open the assignment. Use the desktop controls or select Enter VR in a WebXR browser over HTTPS. In the headset, point at the training wall and select with a controller. Desktop and headset actions use the same server score. Cited SOP lookup and full debrief are available on the page.
5. As trainer, review the completed scorecard, record a readiness decision, and export the JSON record with its scenario version, events and citations.

Use a training SOP approved for sharing with assigned trainees. The simulator uses one stationary virtual scenario and the approved excerpts for cited feedback. Its scorecard records training readiness for supervisor review.
