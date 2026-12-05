# VR_RAG

Frontline workers get the right SOP page in seconds, hands-free, and managers see where procedures fail.

VR_RAG combines a WebXR glasses app, a FastAPI Core Engine, browser workspaces, and companion apps. The core indexes documents, retrieves source pages, manages organisation and product access, and serves the sector workflows.

| Sector pack | Workflow |
| --- | --- |
| Industrial Field Ops | Find procedure friction, review content gaps, and publish approved SOP revisions in ProcOps |
| QSR Opening Auditor | Complete store-opening checks, queue photo evidence offline, and submit for HQ review |
| Cold-Chain Receiving | Capture pallet evidence, submit receipts, and review them in QA |
| VR Safety Simulator | Assign a training room, complete a scored procedure, and review the scorecard |
| Healthcare SOP | Search procedures and review cited answers in a role-scoped workspace |
| Warehouse QC | Record inspection findings and review quality decisions |

[Sector pack guide](backend/packs/README.md)

## Devices

- **WebXR and Quest** — Open the glasses app at `/` in a compatible browser. A desktop browser also supports the non-immersive UI and development emulation.
- **Meta Ray-Ban Display** — The HUD at `/hud` targets the glasses display. Web Apps and WebMCP depend on developer-preview access.
- **Ray-Ban Meta without a display** — The Android companion bridges the glasses through Meta's Wearables Device Access Toolkit. Physical use depends on Meta registration, device eligibility and permissions.
- **Browser** — Use `/workspace` for product access and assignments, `/product-library` for permitted documents, and `/admin` for organisation settings.

[Glasses integration](GLASSES_INTEGRATION.md) · [Expo companion](companion/expo/README.md) · [Android companion](companion/android/README.md)

## Architecture

```mermaid
flowchart LR
    Client["WebXR, HUD, browser workspaces and companions"] --> Core["FastAPI Core Engine"]
    Core --> Packs["Six sector packs"]
    Core --> Index["Document retrieval and source pages"]
    Core --> Store["Local or PostgreSQL app data"]
    Core --> AI["Configured AI providers"]
```

[Architecture review](architecture/enterprise-review.md) · [API guide](docs/api/README.md)

## Develop locally

Start with [CONTRIBUTING.md](CONTRIBUTING.md). On Windows, [SETUP_DEV.bat](SETUP_DEV.bat) installs dependencies and builds the WebXR app. Use [.env.example](.env.example) for local configuration. Leave the database URL empty for offline development and keep credentials out of version control. The contributor guide covers starting the API, the WebXR development server, and running tests.

## Deploy

- **Render backend** — Use the repository's [Render blueprint](render.yaml).
- **Vercel frontend** — Use [vercel.json](vercel.json) and configure the backend origin for that deployment.
- **Docker** — Follow the [deployment guide](deploy/README.md) for the image, VM setup and public smoke checks.

## Project status

The [UI/UX audit](UI_UX_QA_AUDIT_REPORT.md) records local responsive checks and browser workflows, including Cold-Chain submission through QA, QSR offline photo sync through HQ review, and Safety Simulator on desktop and emulated Quest. The audit's remaining release checks are hosted deployment, PostgreSQL RLS, live AI provider accounts, a native Android APK, physical glasses, device permissions, remote media, native capture, and third-party integrations.

[Historical demo README](docs/legacy/README-old-demo.md)
