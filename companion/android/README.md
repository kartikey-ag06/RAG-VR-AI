# RAG-VR-AI Android companion for Ray-Ban Meta

This Android companion connects Meta's Wearables Device Access Toolkit (DAK) to the existing RAG-VR-AI HTTP API. It captures a glasses photo only after an explicit **Capture + ask** tap or when the wearer enables hands-free mode and finishes speaking. It sends the image and utterance to `/api/v1/scan`, displays the answer and citations, and reads the answer using Android text-to-speech. Speech heard while the app is processing a request or reading its answer is ignored to prevent accidental repeat requests.

The glasses camera and on-device speech are DAK capabilities; the RAG service remains the existing backend. The app sends compressed JPEG data (up to 600 KiB before base64 encoding) so the request stays below the backend's documented 1 MB body limit.

## Requirements

- Android Studio with JDK 17 and Android SDK 36.
- Android 12 or newer phone (the app's minimum SDK is 31).
- Meta AI app installed, your glasses paired, and Developer Mode enabled.
- A Meta Wearables Developer Center project. For local Developer Mode, DAK's documented `0` application ID and client token placeholders are used. Replace them with your app credentials for a managed release.
- A public HTTPS RAG-VR-AI backend with the document set and AI provider configured.

Meta lists Ray-Ban Meta Gen 1 and Gen 2 as supported DAK devices; available capabilities can vary by device and region. See the [official DAK FAQ](https://developers.meta.com/wearables/faq/) and [Android SDK](https://github.com/meta/meta-wearables-dat-android).

## Configure and run

1. Open `companion/android` in Android Studio and let Gradle sync.
2. Create `local.properties` in this directory if you have production DAK credentials:

   ```properties
   mwdat_application_id=YOUR_APPLICATION_ID
   mwdat_client_token=YOUR_CLIENT_TOKEN
   ```

   Do not commit this file. With Developer Mode enabled, the app defaults both values to `0`.
3. Run the `app` configuration on your Android phone.
4. Tap **Register this app with Meta AI** and complete the Meta AI handoff.
5. Enter the RAG-VR-AI backend URL in the app and save it. Enter a user token from RAG-VR-AI's `/admin` page when the server requires authentication; the token remains in memory and is not saved.
6. Tap **Connect glasses and start camera + speech**. Grant the glasses camera permission in the Meta AI handoff if requested.
7. Use **Check backend connection** to confirm the service is reachable. For a one-off visual question, type a question and tap **Capture + ask**. To ask by speech with a fresh POV photo for each completed utterance, enable **Send each completed spoken utterance with a fresh photo**.

The response is shown in the app and spoken through Android's current audio output. If your glasses are the selected Bluetooth audio output, the answer should play through them.

## Notes

- The app requires the project server to expose `POST /api/v1/scan` over HTTPS. It sends `image` as a JPEG data URL and `question` as JSON, with the user token in `X-VR-Token` when provided.
- The API key for the model stays on the RAG server; it is never placed in the APK.
- Camera capture is not continuous. The camera stream is maintained only for DAK's capture lifecycle; a still image is sent after the user taps the action or enables hands-free question mode.
- Meta's SDK may require a glasses firmware update before a session can start. Follow the Meta AI app's update prompt, then reconnect.
- This project uses the official Android DAK artifacts from Maven Central (`1.1.0`). The DAK SDK and registration flow are maintained by Meta; check the official SDK repository for updates.
