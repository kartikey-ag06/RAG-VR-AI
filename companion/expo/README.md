# RAG-VR-AI Expo companion for Ray-Ban Meta

Expo/React Native companion that connects Meta's Android Wearables Device Access Toolkit (DAK) to RAG-VR-AI. Type a question or enable hands-free mode. On request, it captures one photo from the glasses, posts it with the question to `POST /api/v1/scan`, shows the answer and citations, and speaks the answer through the phone audio route (which may be the glasses if Bluetooth audio is selected).

The UI is TypeScript. The local Expo module in `modules/ragvr-wearables` wraps Meta's native Android DAK SDK. Expo Go cannot load this custom module; use an EAS development build. EAS builds Android in the cloud, so Android Studio is not required.

## Requirements

- Node.js 22.13+, npm, an Expo account, and EAS CLI (`npm install --global eas-cli`, then `eas login`).
- Android 12+ phone with Meta AI app, Ray-Ban Meta paired, and Developer Mode enabled.
- Public HTTPS RAG-VR-AI backend, vision configured, and documents indexed.
- Meta Wearables DAK Android SDK access. DAK application ID and client token can be set as EAS environment variables for managed release; local Developer Mode defaults to `0` placeholders.

## Build with Expo / EAS

From this directory:

```sh
npm install
npx expo install --fix
npx eas-cli login
npx eas-cli build:configure
npm run eas:dev
```

Install the EAS development APK on your phone, then run `npm start` and open the installed development app. Rebuild after native module changes. `npm run eas:preview` creates an installable preview APK; `npm run eas:production` creates an Android App Bundle.

Set `MWDAT_APPLICATION_ID` and `MWDAT_CLIENT_TOKEN` in EAS project environment variables before managed builds. Do not commit production credentials.

## First use

1. Pair glasses in Meta AI and enable Developer Mode.
2. Enter your public HTTPS server URL and tap **Save URL**; use **Check backend** to verify `/api/v1/health`.
3. Tap **Register with Meta AI** and finish registration in the Meta AI app.
4. Tap **Connect glasses** and grant Bluetooth and glasses camera access.
5. Type a question and tap **Capture + ask**, or enable **Hands-free questions** to send each final spoken utterance with one fresh image.

The optional `X-VR-Token` is held in app memory only. The model API key remains on the RAG server. There is no continuous camera upload.

## Layout

- `App.tsx` — React Native UI, backend API client, citations, and answer speech.
- `modules/ragvr-wearables` — DAK registration, session, camera, speech, and photo compression bridge.
- `plugins/withMetaWearables.js` — Android DAK metadata and registration callback scheme.
- `eas.json` — cloud development, preview APK, and production App Bundle profiles.

## Troubleshooting

- **Native module not found:** use the EAS development build, not Expo Go; rebuild after native changes.
- **Registration handoff fails:** ensure Meta AI is installed and the `ragvrwearables` callback scheme remains configured.
- **Camera denied:** grant camera access in the Meta AI handoff, then reconnect.
- **Scan fails:** confirm HTTPS, `/api/v1/scan`, a working vision provider, and a valid RAG token on protected servers.
- **DAK dependency resolution fails:** verify Meta Developer Center access and check Meta's current Android SDK instructions.

## Review the UI on a PC

Run `npm run preview:web` and open the localhost URL printed by Expo. The web build is a UI-only simulation: registration and connection buttons are simulated, the sample-answer button shows demo text, and glasses camera, speech, and backend requests are disabled. Use the Android EAS development build for real DAK access.

## Cold-Chain headset receiving

1. Install an Android development build with the updated native module. In Cold-Chain Receiving, choose **Show enrollment key**.
2. In Core configuration, set `packs.cold_chain.headset_public_key` for the receiving organisation to that exact public key. The pilot supports one enrolled Android adapter per organisation.
3. Import a purchase order with published SOP-backed SKU rules. In the companion, enter the backend URL, receiver credential and PO ID. Choose **Connect for receiving** and **Start or resume receiving**.
4. Read the active pallet with the glasses. Review or correct the SKU, lot and expiry suggestions, confirm them, and select the observed strip state. The app speaks Core's result. Displayless Ray-Ban Meta glasses have no visual HUD; use audio cues and the phone companion screen.

The Android adapter signs each frame inside the Meta photo-capture callback using its Android Keystore key. Core checks the signature, session, pallet, and frame quality. Label reading is advisory until the worker confirms the fields; strip-color suggestions also require a worker selection. This prevents an uncalibrated model output from silently making a safety decision.

The receiving screen now has hold-to-speak label input through DAK speech, an encrypted Android offline queue for one pallet at a time, and a generic BLE GATT reader. Offline results are explicitly provisional and are rechecked by Core when synced. The BLE reader expects the selected logger's configured characteristic to return UTF-8 JSON shaped as `{"logger_id":"logger-1","max_recorded_c":-19.2,"excursion":false}`. Logger-specific GATT UUIDs and payload formats still need to be confirmed against the actual logger model.

This code establishes enrolled adapter provenance, not hardware attestation. Hardware button mapping, automatic calibrated strip-color classification, and physical-device validation remain separate readiness gates. Validate with sample labels and the target logger before using the workflow for regulated receiving.
