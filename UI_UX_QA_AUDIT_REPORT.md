# End-to-end UI/UX audit

December 4, 2026

## Scope and result

Playwright ran against an isolated local FastAPI instance with disposable test accounts and records. The browser was Microsoft Edge, with Quest 3 emulation for the Safety Simulator. The final responsive sweep returned HTTP 200 on all 132 route and viewport combinations with zero root horizontal overflow. That measures page layout and route availability. Signed-in workflow checks were run separately.

Viewports were 375×812, 390×844, 768×1024, 1366×768, 1440×900 and 1920×1080.

| Surface | Routes checked |
| --- | --- |
| Shared application | `/workspace`, `/product-library`, `/upload`, `/expert`, `/admin` |
| Client workspaces | `/cold-chain`, `/cold-chain/capture`, `/cold-chain/admin`, `/qsr-opening`, `/warehouse`, `/healthcare`, `/procops`, `/safety-simulator`, `/safety-simulator/glasses` |
| Product dashboard aliases | `/api/v1/packs/{healthcare_sop,warehouse_qc,industrial_field_ops}/dashboard` |
| WebXR and developer tools | `/`, `/hud`, `/docs`, `/redoc`, `/docs/oauth2-redirect` |

The web application uses FastAPI-served HTML, shared browser navigation and styling, and product dashboards backed by the existing scoped APIs. The audit followed the route references in [the endpoint inventory](architecture/endpoint-inventory.csv) and [the enterprise architecture review](architecture/enterprise-review.md). The Expo companion and WebXR client are separate build targets.

## Confirmed defects and changes

| Issue | Severity | Reproduction and cause | Fix and verification |
| --- | --- | --- | --- |
| UI-01 | Medium | In Admin, toggle a product and immediately open its settings. The toggle triggered a refresh that replaced interactive cards and could dismiss a drawer opened while the request was in flight. | Mark the product list busy and inert through the refresh, and scope the follow-up to the selected organisation. Playwright exercised enablement followed by settings and discard. |
| UI-02 | Medium | On Upload, update group visibility and refresh the file list. The list request omitted the entered credential, so a restricted file could disappear for an authorised user. | Send the current credential with the list request. Refresh when the credential changes and ignore stale list responses. Playwright saved the metadata and checked that the authorised admin could see the file after signing back in while the signed-out view hid it. |
| UI-03 | Medium | On Upload, try to open the file chooser using Space or Enter. The previous click-only target had no semantic keyboard control. A failed list request also provided no clear inline recovery information. | Use a native file-select button and report list failures in an accessible status region. Playwright opened the chooser with Space and checked the inline HTTP 503 message. |
| UI-04 | Medium | Open an expired or missing Expert call link. The room request was used before its HTTP status was checked, allowing the call flow to proceed with an invalid room. | Check the response before starting the call and show a status for expired, unauthorised or failed room requests. Playwright verified the missing-room message and disabled End call control. |
| UI-05 | Low | On a 375 px viewport, the shared Upload navbar used an extra row because the decorative brand subtitle consumed space needed by the main controls. | Hide the decorative subtitle at 420 px and below while keeping the brand link and navigation. Playwright verified the brand and launch control shared a row at 375 px. |

Files changed are [Admin](backend/static/admin.html), [Expert](backend/static/expert.html), [Upload](backend/static/upload.html), [shared styles](backend/static/product-ui.css) and [Playwright regressions](tests/e2e/release_ui_regressions.py). Field Ops is reached through Workspaces. The shared navbar retains Upload, and Documents was exercised from Upload with the history and shared layout preserved.

## Functional evidence

| Surface | Browser result |
| --- | --- |
| Workspaces | Passed assignment filtering, due and overdue states, completion and reopening. |
| Admin | Passed organisation creation and filtering, product enablement, settings drawer opening and discard. |
| Documents | Passed unauthorised access handling, two synthetic documents, switching pages and browser history. |
| Upload | Passed disposable upload, indexing visibility and deletion in the main workflow. The focused regressions passed keyboard selection, injected list failure, restricted metadata save and credential-dependent visibility. |
| Expert | Passed sign-in empty state and unavailable-room feedback. A live call and remote media were outside this run. |
| Cold-Chain | Passed invalid receiver handling, opening a synthetic order, importing a test JPEG, submitting the receipt and recording a QA rejection. |
| QSR | Passed the manager's six stations, photo retake, offline queue, online sync and HQ submission. HQ opened the scorecard, saved a review and verified the chiller finding, standards, stores and manuals. |
| Warehouse QC and Healthcare SOP | Passed role sign-in and dashboard panels and filters. Automated backend fixtures cover AI-dependent operations; provider-backed browser completion was outside this run. |
| Industrial Field Ops | Passed role-scoped dashboard summary and its shared navigation. Automated fixtures cover draft and revision flows. |
| Safety Simulator | Passed desktop preview, before-start guard, wrong-pick penalty, hint, completion, trainer review and JSON export. Emulated Quest 3 confirmed entry, in-headset result and the scorecard after exiting VR. |
| WebXR | A dedicated browser run rendered the canvas. Physical headset and glasses interaction remain pending. |

Expected signed-out calls returned 401 or 403. The isolated server did not have a local optional LLM configuration. The Swagger OAuth redirect helper reported a missing popup context when loaded directly. The Swagger OAuth handshake was outside this audit.

## Build and regression checks

- Backend pytest with the golden ranking case excluded had 389 passed, 12 skipped and 2 deselected. The separate search test module run had 7 passed.
- The Expo web export, TypeScript check and Vite WebXR production build passed. Vite emitted bundle-size warnings.
- The backend pyflakes scan reported existing unused imports. The findings are outside the modified frontend code.
- The browser regression entry point is `python tests/e2e/release_ui_regressions.py`. It accepts `--base` and `--chrome` and requires a disposable local admin credential in `RAGVR_QA_ADMIN`. Use an isolated server because it creates synthetic records.

## Release verification still pending

The audit did not validate a hosted deploy, PostgreSQL RLS, live provider accounts, a native Android APK or physical glasses. The browser evidence covers the workflows listed above and an automated route sweep. Device permissions, remote media, native capture and third-party integrations need their own release verification.
