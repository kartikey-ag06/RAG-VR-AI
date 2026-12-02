# Cold-chain field acceptance

Record the app commit and APK build ID, Android model and OS, glasses model and firmware, Meta app and DAK versions, logger make/model and firmware, service and characteristic UUIDs, receiving organisation, and test order ID. Use pilot data. A device combination is supported only after its results have been reviewed.

| Exercise | Evidence required for a pass |
| --- | --- |
| Pair and capture | Physical glasses supply the label image. Capture origin, timestamp, and operator-confirmed strip result appear in the receiving record. |
| Poor image | An unreadable label or ambiguous strip requests recapture or manual review. No unconfirmed AI value decides acceptance. |
| Read logger | Operator selects the intended logger and compares its ID, maximum temperature and excursion flag to the logger's own record. |
| Lost connection or different logger | A failed read, new scan or changed characteristic clears the prior reading. No prior device reading attaches to this pallet. |
| Offline and replay | Disconnect after loading the order, record a pallet, reconnect, and retry sync. Inspect the QA portal for one authoritative decision and the expected evidence. |
| Isolation and revocation | Another organisation cannot read the order, photo, or QA export. A revoked or expired receiving key is refused online. |
| QA and export | QA resolves a hold and exports the record. Match the pallet, evidence and disposition to the original pilot order. |

For each exercise record actual outcome, build and device IDs, timestamps, redacted evidence location, reviewer, and pass/fail. Record failed cases before retrying. No physical-device result is claimed by this checklist.
