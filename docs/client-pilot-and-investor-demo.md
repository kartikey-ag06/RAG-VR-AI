# RAG-VR-AI client pilot and investor demo

## Client pilot brief

Cold-Chain Receiving gives a dock operator one workflow to capture a pallet label, verify the suggested readings, and send exceptions to QA. The reviewer sees the original photo, the reason for the hold, and the recorded decision. The pilot uses sample orders first, then moves to representative client labels when the client has approved the scope and evidence rules.

### Before the pilot

| Owner | Prepare | Completion evidence |
| --- | --- | --- |
| Client sponsor | Name the receiving site, shift lead, QA lead, and escalation contact. Agree which products and pallets are in scope. | Named contacts and scope recorded in the kickoff notes |
| Client QA lead | Supply an approved receiving SOP, representative labels and strips, and logger details if used. Decide who reviews holds and what evidence may be kept. | Versioned SOP and approved test cases |
| RAG-VR-AI operator | Configure an isolated organisation. Enable Cold-Chain Receiving, publish the approved SKU rules, and issue separate expiring credentials for receive, review, and publish. | Each role can complete its own job and is denied other roles' write actions |
| Device operator | Install the candidate APK. Pair the glasses in Meta AI, register the companion, and enroll the phone's public adapter key for the pilot organisation. | The app reports that the receiving camera is ready |
| Support lead | Agree who responds to a failed sync, unavailable OCR, lost device, or rollout rollback. | Support contacts and recovery actions recorded |

### Acceptance walkthrough

1. Use the public HTTPS backend in the app. Enter the receiver credential on the device. Import the pilot order through the web receiving screen and open it in Android using the internal order ID. Start the glasses session on Android.
2. Receive a matching test pallet. Compare the preview with the label, confirm the SKU, lot and expiry, record the strip reading, and verify the server outcome.
3. Receive a synthetic mismatch. Check the hold reason and destination. Open the saved photo in QA, record the test disposition, and export the audit.
4. Load an order online, disconnect data while keeping Bluetooth connected, save an inspection, then reconnect. Verify that retrying sync results in one authoritative inspection and one set of evidence.
5. Repeat with a revoked receiver credential and a second organisation. Verify that neither can see the order, its photo, or its export.
6. Test a spoken photo question with a credential that has vision permission. Record the transcript, answer status, and source citations where available.

Record the Android build ID, backend revision, device and firmware, SOP version, timestamps, and expected and actual results. Record manual corrections separately from automatic reads. A failed gate remains open until it is reproduced, corrected, and retested.

### Pilot scorecard

| Metric | How to measure |
| --- | --- |
| Time per pallet | From selecting the pallet to server acknowledgement. Report median and range. |
| Automatic label accuracy | Compare each suggested SKU, lot and expiry with independently verified label ground truth. Report missing reads and wrong reads separately. |
| Evidence quality | Track retakes, unreadable strips, logger mismatches, and accepted photos. |
| Offline recovery | Count queued inspections, successful replays, and duplicate or missing records. |
| QA turnaround | From the server's hold time to the recorded QA decision. |
| Cost per receipt | Add measured model calls, storage, and support overhead for the pilot. |

Establish the manual-process baseline before the pilot. Agree thresholds with the customer before presenting measured savings or reliability.

## Five-minute investor demo

| Time | Show | Explain |
| --- | --- | --- |
| 0:00–0:45 | A synthetic receiving order and one test pallet | The receiving team needs a record it can verify, and QA needs the same evidence when a shipment fails a check. |
| 0:45–2:00 | Glasses capture and phone verification | The operator can correct an uncertain read. The receiving rules use confirmed observations. |
| 2:00–3:00 | A lot mismatch and the QA evidence view | Show the original image, the expected and observed lot, the disposition, and the audit record. |
| 3:00–4:00 | QSR store checklist and HQ readiness board | Show the same capture and review pattern on a phone across multiple stores. |
| 4:00–5:00 | Pilot scorecard and roadmap | Explain what the next pilot measures and which milestones funding would accelerate. |

Use the completed synthetic GLASSES-P1 review as recorded evidence. The stored glasses image was retrieved in QA, the operator entered the known label fields manually, and QA rejected the pallet after a lot mismatch. Demonstrate automatic reading as live only after the new Android build passes a fresh field capture. Keep a screen recording of the signed-in pilot walkthrough ready if live pairing fails.

### Investor narrative

- **Initial buyer** Receiving operations and QA teams that reconcile pallet evidence and decide holds across sites.
- **Product** A shared RAG and evidence platform with isolated organisations, role-specific tools, and an audit trail. Cold-chain is the initial workflow. QSR is the second proof of reuse.
- **Evidence today** A synthetic physical glasses capture passed through to stored evidence and recorded QA rejection. QSR passed browser capture, offline sync, and HQ submission with a synthetic camera stream. Other product workflows have prototype or test evidence.
- **Commercial model to validate** Compare a site subscription with usage-based pricing during discovery. Model support, hardware, model inference, and storage costs before setting prices.
- **Funding milestones** Repeatable hardware onboarding, a measured customer trial, release and recovery evidence, and a documented onboarding path for the second product.
- **Questions to answer with management** Pilot sponsor and launch date, requested funding amount and runway, pricing hypothesis, ownership of demo materials, and the milestones that define success.

## Release candidate evidence

- Android 1.0.1, build 2, Expo preview build 5dca0b89-9638-4bbe-811b-765c3b0435a5. The TypeScript check and signed APK build passed. The pilot phone was absent from USB when the build finished.
- Backend image ragvr-backend:pilot-rc1. Local image ID sha256:3c981f0d4cb47df430191a23eebb0bd25f860a843a574e16590809b961e658a5. The candidate includes tracked local backend changes on top of 40254c5. The loopback container passed health and six product-route checks.
- Signed headset capture, frame validation, duplicate protection and offline replay passed over real HTTP against the backend container using synthetic evidence.
- 58 targeted backend regressions and 18 storage tests passed. The PostgreSQL 16 pgvector drill verified restricted-role denial and restored the marker records and policy from a dump.
- Production promotion, full document row policies, a client onboarding rehearsal, and hardware acceptance of the new APK remain open.

## P0 data and evidence approval

Complete these decisions for each participating organisation and product before using client data. Record the approver, approval date and configuration evidence with the pilot handover.

| Decision | Record and verify |
| --- | --- |
| AI routing | Record approved endpoint URLs, regions, allowed data types and who may change them. Test primary and fallback routing against platform, organisation and product restrictions. Verify residency and retention commitments with the provider. |
| Receiving evidence | Identify which labels, photos and logs may be captured. Record their storage location, authorised roles, export rules and how operators should handle unreadable observations. |
| Retention and deletion | Agree retention periods for receipts, originals, exports, audit logs and backups. Record the deletion owner, legal-hold process and how deletion will be verified independently in each store. Automated retention and backup deletion remain open. |
| Access lifecycle | Record named owners for receiver, publisher and QA access. Use time-limited pilot keys and verify revocation and cross-organisation denials with synthetic data. |

Testing deployment 9340d05 passed its release smoke. Synthetic receipt RLS-BE263DBDF7 reached a QA rejection with the evidence download and audit export verified. A second organisation could not retrieve the receipt or its photo. This exercise ran under application-level tenant checks and used synthetic image evidence.
