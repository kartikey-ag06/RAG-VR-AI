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
2. Open `/cold-chain/admin` with a publisher key. Upload the approved SOP PDF, refresh the indexed PDF list, and preview its page. For labelled drafts, put one field per line and begin each SKU block with `SKU:`. Use labels `Product name:`, `Min C:`, `Max C:`, `Shelf days:`, `Passing strip:`, `Assigned bay:`, `Quarantine zone:`, `Clause:`, and optionally `GTIN:`. Check each field and citation against the PDF before publishing. For other layouts, use the page preview with the manual form.
3. Open `/cold-chain/capture` with a receiver key. Preview and import a UTF-8 CSV or a JSON array with `pallet_id`, `sku`, and optional `expected_lot`. Start the receiving session while connected to cache its approved rules. Use the phone camera, a connected glasses companion, or a photo imported from the companion.
4. Verify each label and its strip before saving. Unclear observations keep the pallet pending for retry. A quarantine shows the destination and cited SOP clause. Enable audio feedback on the receiver only if audible cues suit the dock. The capture date in UTC determines remaining shelf life.
5. Open `/cold-chain/admin` with a QA reviewer key. Open a purchase order to filter its receiving log by verdict, view evidence, and record a disposition for a held pallet. Export the log as CSV or download `receiving.json` and JPEG evidence in a ZIP.

The device queues captures from a prepared SOP-backed session and syncs them through the Core after reconnecting. Cloud transcription needs a connection. Use persistent database and blob storage for deployments whose disk is ephemeral.

For an SOP-backed rule, enter its product GTIN when it differs from the SKU. Taking a label photo checks image size, blur, central glare and brightness, then compares it with the previous accepted capture for the same pallet and receiver. Dark frames suggest using the camera torch.

The capture screen reads GS1-128 and QR labels with supported GS1 fields first. If required barcode fields are missing, a receiver key with vision scope can request transcription from the configured vision provider. Issue a new receiver key in Admin Centre if the existing key lacks vision scope. Barcode fields can populate the form. Review OCR suggestions against the label and enter only values you can verify. Confirm the strip separately when it is absent from the read. Extraction previews the Phase 1 verifier result, and saving records the final decision and photo.

### Glasses companion adapter

A companion host can open `/cold-chain/capture` in a WebView and provide `window.ColdChainCompanion.postMessage(json)` or an iOS `coldChainCompanion` message handler. A user request sends `{"type":"cold-chain:capture","id":"<request-id>"}`. Capture one frame through the host camera integration and call `window.coldChainReceiveFrame(id, jpegDataUrl)` in that page within 12 seconds. The page ignores unmatched or expired requests. When the host provides `window.ColdChainCompanion.getStream()` returning a browser `MediaStream` with video tracks, the operator can instead open a live preview. Both inputs use the same JPEG and verifier pipeline as phone captures. The browser can also import a JPEG, PNG or WebP exported by the companion.

## VR Safety Simulator

Training rooms are built by our team for each client: one `room.json` per room in
`backend/packs/safety_simulator/rooms/<room-id>/` (3D objects, ordered steps, scoring). A room lists the client
organisations that may use it, or `["*"]` for demo rooms. **How to build one:** [rooms/README.md](safety_simulator/rooms/README.md)
(template, check command, field reference, checklist).

1. **Admin Centre:** select the organisation, enable VR Safety Simulator under Packs, and create one trainer key and **one trainee key per person**. A second active key with the same name and role is refused; the card lists every simulator key with **Revoke** (a person who leaves, a lost key). A trainee key also shows its glasses sign-in link once, when it is created.
2. **Trainer, Rooms tab:** preview a room in 3D, then assign it to a trainee. The assignment keeps a frozen copy of that room version. A trainee can have each room open only once at a time (the form shows who has it open).
3. **Trainee:** each assignment is a tag on *My rooms*. Start, then select objects in the order the procedure requires. Each wrong selection costs the room's penalty and shows feedback; hints are free but counted. The server keeps the score and the time limit.
4. **Trainer, Assignments tab:** filter by trainee or state (to review, not finished, finished, cancelled). Open a scorecard (pass mark, mistakes, hints, time, every choice), record a readiness decision, export the JSON record, or **assign the room again** (e.g. after "Repeat training"). An assignment that has not been started can be **cancelled**; it stays in the record as cancelled.
5. **Trainer, Trainees tab:** progress per person (assigned, open, passed, last result). Two keys with the same name are shown with their key id, with a note to have the unused one revoked.

Devices (same rooms, same scoring, the answer key stays on the server):

| Device | Open | How the trainee selects |
| --- | --- | --- |
| VR headset (Quest, WebXR) | `/safety-simulator` → Enter VR | point + trigger, or pinch; left stick walks, right stick turns |
| Desktop / laptop | `/safety-simulator` | drag to look, WASD to walk, click; or "Select an object from a list instead" |
| Meta Ray-Ban Display | the glasses sign-in link shown when a practice key is created (`/safety-simulator/glasses#key=…`) | D-pad / Neural Band through a list of the room's objects; optional Meta AI voice |

The scorecard records simulation readiness for supervisor review, not a competence certificate.
