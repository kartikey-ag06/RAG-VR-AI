package expo.modules.ragvrwearables

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import com.meta.wearable.dat.camera.Camera
import com.meta.wearable.dat.camera.addCamera
import com.meta.wearable.dat.camera.types.PhotoData
import com.meta.wearable.dat.camera.types.StreamConfiguration
import com.meta.wearable.dat.camera.types.StreamState
import com.meta.wearable.dat.camera.types.VideoQuality
import com.meta.wearable.dat.core.Wearables
import com.meta.wearable.dat.core.selectors.AutoDeviceSelector
import com.meta.wearable.dat.core.session.DeviceSession
import com.meta.wearable.dat.core.session.DeviceSessionState
import com.meta.wearable.dat.core.types.Permission
import com.meta.wearable.dat.core.types.PermissionStatus
import com.meta.wearable.dat.core.types.RegistrationState
import com.meta.wearable.dat.speech.addSpeech
import com.meta.wearable.dat.speech.removeSpeech
import com.meta.wearable.dat.speech.types.SpeechState
import expo.modules.kotlin.Promise
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.util.concurrent.atomic.AtomicInteger

class RagVrWearablesModule : Module() {
  private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
  private var session: DeviceSession? = null
  private var camera: Camera? = null
  private var cameraReady = false
  private var receivingOnly = false
  private var isRegistered = false
  private var speechJob: Job? = null
  private var receivingSpeechJob: Job? = null
  private var removeReceivingSpeech: (() -> Unit)? = null
  private var pendingSpeechStart: Promise? = null
  private var registrationJob: Job? = null
  private var cameraLauncher: ActivityResultLauncher<Permission>? = null
  private var microphoneLauncher: ActivityResultLauncher<Permission>? = null
  private var blePermissionsLauncher: ActivityResultLauncher<Array<String>>? = null
  private var pendingBleAction: (() -> Unit)? = null
  private var offlineQueue: OfflineQueueStore? = null
  private var bleLoggerClient: BleLoggerClient? = null
  private var bluetoothLauncher: ActivityResultLauncher<String>? = null
  private var pendingConnect: Promise? = null
  private var connectTimeout: Job? = null
  private val launcherId = AtomicInteger()

  override fun definition() = ModuleDefinition {
    Name("RagVrWearables")
    Events("onStatus", "onTranscript")
    OnCreate {
      val context = appContext.reactContext?.applicationContext ?: appContext.activityProvider?.currentActivity?.applicationContext
      if (context != null) {
        Wearables.initialize(context).onFailure { error, _ -> emitStatus("DAK initialization failed: ${error.description}") }
        registrationJob?.cancel()
        registrationJob = scope.launch {
          Wearables.registrationState.collect { state ->
            isRegistered = state == RegistrationState.REGISTERED
            emitStatus("Meta registration: $state")
          }
        }
      } else emitStatus("Waiting for Android application context.")
    }
    Function("getRegistrationState") { Wearables.registrationState.value.toString() }
    AsyncFunction("register") { promise: Promise ->
      val activity = appContext.activityProvider?.currentActivity as? ComponentActivity
      if (activity == null) promise.reject("RAGVR_NO_ACTIVITY", "Open the app before registering with Meta AI.", null)
      else try {
        emitStatus("Opening Meta AI registration…")
        Wearables.startRegistration(activity)
        promise.resolve(true)
      } catch (error: Exception) {
        promise.reject("RAGVR_REGISTER_FAILED", error.message ?: "Could not start Meta registration.", error)
      }
    }
    AsyncFunction("connect") { forReceiving: Boolean, promise: Promise ->
      if (session != null) {
        if (forReceiving == receivingOnly) promise.resolve(true)
        else promise.reject("RAGVR_RECEIVING_MODE", "Disconnect before switching the glasses mode.", null)
        return@AsyncFunction
      }
      if (!isRegistered) { promise.reject("RAGVR_NOT_REGISTERED", "Register this app with Meta AI first.", null); return@AsyncFunction }
      val activity = appContext.activityProvider?.currentActivity as? ComponentActivity
      if (activity == null) { promise.reject("RAGVR_NO_ACTIVITY", "The Android activity is unavailable.", null); return@AsyncFunction }
      pendingConnect?.reject("RAGVR_REPLACED", "A newer connection request replaced this one.", null)
      pendingConnect = promise
      connectTimeout?.cancel()
      connectTimeout = scope.launch {
        delay(25_000)
        if (pendingConnect === promise) abortConnect("The glasses did not connect. Check Meta AI and try again.")
      }
      receivingOnly = forReceiving
      requestBluetooth(activity)
    }
    AsyncFunction("capturePhoto") { promise: Promise ->
      capture(promise) { it }
    }
    AsyncFunction("getReceivingPublicKey") { ReceivingFrameSigner.publicKey() }
    AsyncFunction("captureReceivingFrame") { orderId: String, sessionId: String, palletId: String, promise: Promise ->
      if (!receivingOnly) {
        promise.reject("RAGVR_RECEIVING_MODE", "Connect the Meta glasses for receiving first.", null)
        return@AsyncFunction
      }
      capture(promise) { jpeg -> ReceivingFrameSigner.sign(orderId, sessionId, palletId, jpeg.substringAfter(',')) }
    }
    AsyncFunction("startReceivingSpeech") { promise: Promise ->
      val activeSession = session
      if (!receivingOnly || activeSession == null) {
        promise.reject("RAGVR_RECEIVING_MODE", "Connect the glasses for receiving before using voice input.", null)
        return@AsyncFunction
      }
      if (removeReceivingSpeech != null) { promise.resolve(true); return@AsyncFunction }
      pendingSpeechStart?.reject("RAGVR_REPLACED", "A newer voice request replaced this one.", null)
      pendingSpeechStart = promise
      scope.launch {
        Wearables.checkPermissionStatus(Permission.MICROPHONE).onSuccess { permission ->
          if (permission == PermissionStatus.Granted) attachReceivingSpeech(activeSession)
          else requestMicrophonePermission()
        }.onFailure { error, _ ->
          pendingSpeechStart?.reject("RAGVR_MIC_PERMISSION", error.description, null)
          pendingSpeechStart = null
        }
      }
    }
    AsyncFunction("stopReceivingSpeech") { promise: Promise ->
      stopReceivingSpeech()
      promise.resolve(true)
    }
    AsyncFunction("saveQueuedInspection") { payload: String -> offlineQueueStore().saveInspection(payload) }
    AsyncFunction("listQueuedInspections") { orderId: String -> offlineQueueStore().listInspections(orderId) }
    AsyncFunction("removeQueuedInspection") { id: String -> offlineQueueStore().removeInspection(id) }
    AsyncFunction("saveReceivingContext") { orderId: String, payload: String ->
      offlineQueueStore().saveContext(orderId, payload)
    }
    AsyncFunction("getReceivingContext") { orderId: String -> offlineQueueStore().getContext(orderId) }
    AsyncFunction("scanBleLoggers") { promise: Promise ->
      ensureBlePermissions(promise) {
        try {
          bleClient().scan { devices ->
            val result = org.json.JSONArray()
            devices.forEach { device -> result.put(org.json.JSONObject(device)) }
            promise.resolve(result.toString())
          }
        } catch (error: Exception) { promise.reject("RAGVR_BLE_SCAN", error.message ?: "Could not scan for loggers.", error) }
      }
    }
    AsyncFunction("readBleLogger") { address: String, service: String, characteristic: String, promise: Promise ->
      ensureBlePermissions(promise) {
        try {
          bleClient().read(address, service, characteristic) { result ->
            result.onSuccess(promise::resolve)
              .onFailure { error -> promise.reject("RAGVR_BLE_READ", error.message ?: "Could not read the logger.", error) }
          }
        } catch (error: Exception) { promise.reject("RAGVR_BLE_READ", error.message ?: "Could not read the logger.", error) }
      }
    }
    AsyncFunction("disconnect") { promise: Promise -> stopSession(); promise.resolve(true) }
    OnDestroy { stopSession(); registrationJob?.cancel(); scope.cancel() }
  }

  private fun capture(promise: Promise, result: (String) -> Any) {
    val activeCamera = camera
    if (!cameraReady || activeCamera == null) {
      promise.reject("RAGVR_CAMERA_NOT_READY", "Connect the glasses and wait for the camera to become ready.", null)
      return
    }
    scope.launch {
      try {
        activeCamera.stream.capturePhoto()
          .onSuccess { photo -> promise.resolve(result(photo.toJpegDataUrl())) }
          .onFailure { error, _ -> promise.reject("RAGVR_CAPTURE_FAILED", error.description, RuntimeException(error.description)) }
      } catch (error: Exception) {
        promise.reject("RAGVR_CAPTURE_FAILED", error.message ?: "Photo capture failed.", error)
      }
    }
  }

  private fun requestBluetooth(activity: ComponentActivity) {
    if (ContextCompat.checkSelfPermission(activity, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED) {
      openSession(); return
    }
    val launcher = bluetoothLauncher ?: activity.activityResultRegistry.register(
      "ragvr-bluetooth-${launcherId.incrementAndGet()}", ActivityResultContracts.RequestPermission()
    ) { granted ->
      if (granted) openSession() else failConnect("Bluetooth permission is needed to connect to the glasses.")
    }.also { bluetoothLauncher = it }
    launcher.launch(Manifest.permission.BLUETOOTH_CONNECT)
  }

  private fun openSession() {
    if (pendingConnect == null) return
    emitStatus("Connecting to Ray-Ban Meta glasses…")
    Wearables.createSession(AutoDeviceSelector()).onSuccess { newSession ->
      session = newSession
      scope.launch {
        newSession.state.collect { state ->
          if (session !== newSession) return@collect
          emitStatus("Glasses session: $state")
          when (state) {
            DeviceSessionState.STARTED -> {
              connectTimeout?.cancel(); connectTimeout = null
              pendingConnect?.resolve(true); pendingConnect = null
              checkCameraPermission(newSession)
            }
            DeviceSessionState.STOPPED -> {
              if (pendingConnect != null) failConnect("The glasses session stopped while connecting. Try again.")
              cameraReady = false; camera = null; speechJob?.cancel(); session = null
            }
            else -> Unit
          }
        }
      }
      scope.launch {
        newSession.errors.collect { error ->
          if (session !== newSession) return@collect
          val message = "Glasses session error: ${error.description}"
          if (pendingConnect != null) abortConnect(message) else emitStatus(message)
        }
      }
      newSession.start()
    }.onFailure { error, _ -> failConnect("Could not open glasses session: ${error.description}") }
  }

  private fun checkCameraPermission(activeSession: DeviceSession) {
    scope.launch {
      Wearables.checkPermissionStatus(Permission.CAMERA).onSuccess { permission ->
        if (permission == PermissionStatus.Granted) startCamera(activeSession) else requestCameraPermission()
      }.onFailure { error, _ -> emitStatus("Could not check camera access: ${error.description}") }
    }
  }

  private fun requestCameraPermission() {
    val activity = appContext.activityProvider?.currentActivity as? ComponentActivity
    if (activity == null) { emitStatus("Return to the app to grant glasses camera permission."); return }
    val launcher = cameraLauncher ?: activity.activityResultRegistry.register(
      "ragvr-camera-${launcherId.incrementAndGet()}", Wearables.RequestPermissionContract()
    ) { result ->
      result.onSuccess { permission ->
        if (permission == PermissionStatus.Granted) session?.let(::startCamera)
        else emitStatus("Camera permission was not granted in the Meta AI app.")
      }.onFailure { error, _ -> emitStatus("Camera permission failed: ${error.description}") }
    }.also { cameraLauncher = it }
    launcher.launch(Permission.CAMERA)
  }
  private fun startCamera(activeSession: DeviceSession) {
    if (camera != null) return
    activeSession.addCamera(StreamConfiguration(videoQuality = VideoQuality.LOW, frameRate = 7, compressVideo = true))
      .onSuccess { newCamera ->
        camera = newCamera
        var microphoneChecked = false
        scope.launch {
          newCamera.stream.state.collect { state ->
            cameraReady = state == StreamState.STREAMING
            if (cameraReady) emitStatus(if (receivingOnly) "Glasses connected. Receiving camera is ready."
              else "Glasses connected. Camera is ready.")
            if (cameraReady && !receivingOnly && !microphoneChecked) {
              microphoneChecked = true
              checkQuestionMicrophone(activeSession)
            }
          }
        }
        newCamera.stream.start().onFailure { error, _ ->
          camera = null; cameraReady = false
          emitStatus("Could not start glasses camera: ${error.description}")
        }
      }.onFailure { error, _ -> emitStatus("Could not attach glasses camera: ${error.description}") }
  }

  private fun checkQuestionMicrophone(activeSession: DeviceSession) {
    scope.launch {
      Wearables.checkPermissionStatus(Permission.MICROPHONE).onSuccess { permission ->
        if (session !== activeSession) return@onSuccess
        if (permission == PermissionStatus.Granted) startSpeech(activeSession)
        else requestMicrophonePermission()
      }.onFailure { error, _ -> emitStatus("Could not check glasses microphone access: ${error.description}") }
    }
  }

  private fun startSpeech(activeSession: DeviceSession) {
    speechJob?.cancel()
    activeSession.addSpeech().onSuccess { speech ->
      speechJob = scope.launch {
        launch {
          speech.state.collect { state ->
            if (state == SpeechState.STARTED) emitStatus("Glasses speech is listening.")
            if (state == SpeechState.STOPPED) emitStatus("Glasses speech stopped.")
          }
        }
        launch {
          speech.transcriptions.collect { result ->
            if (result?.isFinal == true && result.text.isNotBlank()) sendEvent("onTranscript", mapOf("text" to result.text.trim()))
          }
        }
      }
      speech.start().onFailure { error, _ -> emitStatus("Could not start glasses speech: ${error.description}") }
    }.onFailure { error, _ -> emitStatus("Could not attach glasses speech: ${error.description}") }
  }

  private fun requestMicrophonePermission() {
    val activity = appContext.activityProvider?.currentActivity as? ComponentActivity
    if (activity == null) {
      pendingSpeechStart?.reject("RAGVR_NO_ACTIVITY", "Return to the app to grant glasses microphone permission.", null)
      pendingSpeechStart = null
      return
    }
    val launcher = microphoneLauncher ?: activity.activityResultRegistry.register(
      "ragvr-microphone-${launcherId.incrementAndGet()}", Wearables.RequestPermissionContract()
    ) { result ->
      result.onSuccess { permission ->
        val pending = pendingSpeechStart
        if (permission == PermissionStatus.Granted) {
          if (pending != null) session?.let(::attachReceivingSpeech)
          else if (!receivingOnly) session?.let(::startSpeech)
        } else {
          emitStatus("Glasses microphone permission was not granted.")
          pending?.reject("RAGVR_MIC_PERMISSION", "Glasses microphone permission was not granted.", null)
          pendingSpeechStart = null
        }
      }.onFailure { error, _ ->
        emitStatus("Glasses microphone permission failed: ${error.description}")
        pendingSpeechStart?.reject("RAGVR_MIC_PERMISSION", error.description, null)
        pendingSpeechStart = null
      }
    }.also { microphoneLauncher = it }
    launcher.launch(Permission.MICROPHONE)
  }

  private fun attachReceivingSpeech(activeSession: DeviceSession) {
    val promise = pendingSpeechStart ?: return
    activeSession.addSpeech().onSuccess { speech ->
      val collector = scope.launch {
        launch { speech.state.collect { state -> emitStatus("Glasses voice input: $state") } }
        launch {
          speech.transcriptions.collect { result ->
            if (result?.isFinal == true && result.text.isNotBlank()) {
              sendEvent("onTranscript", mapOf("text" to result.text.trim(), "mode" to "receiving"))
            }
          }
        }
      }
      speech.start().onSuccess {
        receivingSpeechJob = collector
        removeReceivingSpeech = {
          collector.cancel()
          activeSession.removeSpeech().onFailure { error, _ -> emitStatus("Could not stop glasses voice input: ${error.description}") }
          receivingSpeechJob = null
          removeReceivingSpeech = null
        }
        pendingSpeechStart = null
        promise.resolve(true)
      }.onFailure { error, _ ->
        collector.cancel()
        activeSession.removeSpeech()
        pendingSpeechStart = null
        promise.reject("RAGVR_SPEECH_START", error.description, null)
      }
    }.onFailure { error, _ ->
      pendingSpeechStart = null
      promise.reject("RAGVR_SPEECH_ATTACH", error.description, null)
    }
  }

  private fun stopReceivingSpeech() {
    pendingSpeechStart?.reject("RAGVR_SPEECH_CANCELLED", "Voice input was released before it started.", null)
    pendingSpeechStart = null
    removeReceivingSpeech?.invoke()
    receivingSpeechJob?.cancel()
    receivingSpeechJob = null
  }

  private fun abortConnect(message: String) {
    val failedSession = session
    failConnect(message)
    failedSession?.stop()
  }

  private fun failConnect(message: String) {
    connectTimeout?.cancel(); connectTimeout = null
    pendingConnect?.reject("RAGVR_CONNECT_FAILED", message, null)
    pendingConnect = null; session = null; emitStatus(message)
  }

  private fun stopSession() {
    stopReceivingSpeech()
    connectTimeout?.cancel(); connectTimeout = null
    pendingConnect?.reject("RAGVR_DISCONNECTED", "Glasses connection was cancelled.", null)
    pendingConnect = null; speechJob?.cancel(); speechJob = null
    cameraReady = false; camera?.stop(); camera = null
    session?.stop(); session = null
    emitStatus("Glasses disconnected.")
  }

  private fun emitStatus(message: String) = sendEvent("onStatus", mapOf("message" to message))

  private fun offlineQueueStore(): OfflineQueueStore {
    offlineQueue?.let { return it }
    val context = appContext.reactContext?.applicationContext
      ?: throw IllegalStateException("Android application context is unavailable.")
    return OfflineQueueStore(context).also { offlineQueue = it }
  }

  private fun bleClient(): BleLoggerClient {
    bleLoggerClient?.let { return it }
    val context = appContext.reactContext?.applicationContext
      ?: throw IllegalStateException("Android application context is unavailable.")
    return BleLoggerClient(context).also { bleLoggerClient = it }
  }

  private fun ensureBlePermissions(promise: Promise, action: () -> Unit) {
    val activity = appContext.activityProvider?.currentActivity as? ComponentActivity
    if (activity == null) { promise.reject("RAGVR_NO_ACTIVITY", "Open the app to grant Bluetooth permissions.", null); return }
    val permissions = arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
    if (permissions.all { ContextCompat.checkSelfPermission(activity, it) == PackageManager.PERMISSION_GRANTED }) {
      action(); return
    }
    pendingBleAction = action
    val launcher = blePermissionsLauncher ?: activity.activityResultRegistry.register(
      "ragvr-ble-${launcherId.incrementAndGet()}", ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
      val pending = pendingBleAction
      pendingBleAction = null
      if (results.values.all { it }) pending?.invoke()
      else promise.reject("RAGVR_BLE_PERMISSION", "Bluetooth scan and connect permissions are required for logger readings.", null)
    }.also { blePermissionsLauncher = it }
    launcher.launch(permissions)
  }

  private fun PhotoData.toJpegDataUrl(): String {
    val source = when (this) {
      is PhotoData.Bitmap -> bitmap.copy(Bitmap.Config.ARGB_8888, false)
        ?: throw IllegalStateException("Captured bitmap could not be copied.")
      is PhotoData.HEIC -> {
        val buffer: ByteBuffer = data.duplicate().apply { rewind() }
        val bytes = ByteArray(buffer.remaining()).also(buffer::get)
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
          ?: throw IllegalStateException("Captured HEIC photo could not be decoded.")
      }
    }
    try {
      val maxBytes = 510 * 1024
      var scale = minOf(1f, 1400f / maxOf(source.width, source.height))
      while (scale >= 0.25f) {
        val scaled = if (scale < 0.999f) Bitmap.createScaledBitmap(source, (source.width * scale).toInt().coerceAtLeast(1), (source.height * scale).toInt().coerceAtLeast(1), true) else source
        try {
          for (quality in listOf(82, 72, 62, 52)) {
            val output = ByteArrayOutputStream()
            scaled.compress(Bitmap.CompressFormat.JPEG, quality, output)
            val jpeg = output.toByteArray()
            if (jpeg.size <= maxBytes) return "data:image/jpeg;base64," + Base64.encodeToString(jpeg, Base64.NO_WRAP)
          }
        } finally { if (scaled !== source) scaled.recycle() }
        scale *= 0.75f
      }
      throw IllegalStateException("Could not compress the captured photo small enough to send.")
    } finally { source.recycle() }
  }
}
