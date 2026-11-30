package ai.ragvr.companion

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.text.InputType
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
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
import com.meta.wearable.dat.speech.types.SpeechState
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Locale

class MainActivity : ComponentActivity(), TextToSpeech.OnInitListener {
    private lateinit var statusView: TextView
    private lateinit var answerView: TextView
    private lateinit var backendUrlField: EditText
    private lateinit var tokenField: EditText
    private lateinit var questionField: EditText
    private lateinit var handsFreeSwitch: Switch

    private var session: DeviceSession? = null
    private var speechJob: Job? = null
    private var cameraReady = false
    private var cameraStartRequested = false
    private var isRegistered = false
    private var isAsking = false
    @Volatile private var isSpeaking = false
    private var ttsReady = false
    private var pendingQuestion: String? = null
    private var tts: TextToSpeech? = null

    private val cameraPermissionLauncher = registerForActivityResult(Wearables.RequestPermissionContract()) { result ->
        result.onSuccess { status ->
            if (status == PermissionStatus.Granted) startCamera(session)
            else {
                cameraStartRequested = false
                showStatus("Camera permission was not granted in the Meta AI app.")
            }
        }.onFailure { error, _ ->
            cameraStartRequested = false
            showStatus("Camera permission failed: ${error.description}")
        }
    }

    private val bluetoothPermissionLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) openGlassesSession() else showStatus("Bluetooth permission is needed to connect to the glasses.")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        tts = TextToSpeech(this, this)
        buildScreen()
        backendUrlField.setText(getSharedPreferences("ragvr", MODE_PRIVATE).getString("backend_url", ""))
        lifecycleScope.launch {
            Wearables.registrationState.collect { state ->
                isRegistered = state == RegistrationState.REGISTERED
                showStatus("Meta registration: $state")
            }
        }
    }

    private fun buildScreen() {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(18), dp(20), dp(24))
        }
        val scroll = ScrollView(this).apply { addView(root) }
        setContentView(scroll)

        root.addView(label("RAG-VR-AI · Ray-Ban Meta", 23, true))
        root.addView(label("Speak a question while the app is listening. It captures one photo from the glasses, asks your RAG backend, then reads the answer aloud.", 15))

        root.addView(section("Backend"))
        backendUrlField = edit("https://your-rag-vr-ai-backend.example", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        root.addView(backendUrlField)
        tokenField = edit("User token from RAG-VR-AI /admin (kept in memory only)", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
        tokenField.isSaveEnabled = false
        root.addView(tokenField)
        root.addView(button("Save backend URL") { saveBackendUrl() })
        root.addView(button("Check backend connection") { checkBackend() })

        root.addView(section("Glasses"))
        root.addView(button("Register this app with Meta AI") { registerApp() })
        root.addView(button("Connect glasses and start camera + speech") { connectGlasses() })
        root.addView(button("Retry camera access") { session?.let(::checkCameraPermission) })
        root.addView(button("Disconnect glasses") { disconnectGlasses() })
        handsFreeSwitch = Switch(this).apply {
            text = "Send each completed spoken utterance with a fresh photo"
            isChecked = false
        }
        root.addView(handsFreeSwitch)
        root.addView(label("The camera is used only after you press Capture + ask, or when hands-free mode is enabled and a spoken utterance completes.", 13))

        root.addView(section("Ask RAG-VR-AI"))
        questionField = edit("Ask about what the glasses can see…", InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE)
        questionField.minLines = 2
        questionField.maxLines = 4
        root.addView(questionField)
        root.addView(button("Capture + ask") { askWithPhoto(questionField.text.toString().trim()) })

        statusView = label("Not connected", 14, true)
        statusView.setPadding(0, dp(14), 0, dp(8))
        root.addView(statusView)
        answerView = label("Answers and citations will appear here.", 16)
        answerView.setPadding(0, dp(8), 0, dp(18))
        root.addView(answerView)
    }

    private fun connectGlasses() {
        if (session != null) {
            showStatus("A glasses session is already open.")
            return
        }
        if (!isRegistered) {
            showStatus("Register the app with Meta AI first, then connect the glasses.")
            return
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            bluetoothPermissionLauncher.launch(Manifest.permission.BLUETOOTH_CONNECT)
            return
        }
        openGlassesSession()
    }

    private fun openGlassesSession() {
        showStatus("Opening a glasses session…")
        Wearables.createSession(AutoDeviceSelector()).onSuccess { newSession ->
            session = newSession
            lifecycleScope.launch {
                newSession.state.collect { state ->
                    showStatus("Glasses session: $state")
                    if (state == DeviceSessionState.STARTED) {
                        startSpeech(newSession)
                        if (!cameraStartRequested) {
                            cameraStartRequested = true
                            checkCameraPermission(newSession)
                        }
                    } else if (state == DeviceSessionState.STOPPED) {
                        cameraReady = false
                        cameraStartRequested = false
                        activeCamera = null
                        pendingQuestion = null
                        speechJob?.cancel()
                        session = null
                    }
                }
            }
            lifecycleScope.launch {
                newSession.errors.collect { error -> showStatus("Glasses session error: ${error.description}") }
            }
            newSession.start()
        }.onFailure { error, _ ->
            session = null
            cameraStartRequested = false
            showStatus("Could not open glasses session: ${error.description}")
        }
    }

    private fun registerApp() {
        showStatus("Opening Meta AI to register the companion app…")
        Wearables.startRegistration(this)
    }

    private fun checkCameraPermission(activeSession: DeviceSession) {
        lifecycleScope.launch {
            Wearables.checkPermissionStatus(Permission.CAMERA)
                .onSuccess { permission ->
                    if (permission == PermissionStatus.Granted) startCamera(activeSession)
                    else cameraPermissionLauncher.launch(Permission.CAMERA)
                }
                .onFailure { error, _ -> showStatus("Could not check camera access: ${error.description}") }
        }
    }

    private fun startCamera(activeSession: DeviceSession?) {
        val current = activeSession ?: return
        if (activeCamera != null || cameraReady) return
        current.addCamera(StreamConfiguration(videoQuality = VideoQuality.LOW, frameRate = 7, compressVideo = true))
            .onSuccess { camera ->
                activeCamera = camera
                camera.stream.state.let { stateFlow ->
                    lifecycleScope.launch {
                        stateFlow.collect { state ->
                            cameraReady = state == StreamState.STREAMING
                            if (cameraReady) {
                                showStatus("Glasses connected; camera ready. Speak a question or tap Capture + ask.")
                                pendingQuestion?.also { question ->
                                    pendingQuestion = null
                                    askWithPhoto(question)
                                }
                            }
                        }
                    }
                }
                camera.stream.start().onFailure { error, _ ->
                    activeCamera = null
                    cameraStartRequested = false
                    showStatus("Could not start glasses camera: ${error.description}")
                }
            }
            .onFailure { error, _ ->
                cameraStartRequested = false
                showStatus("Could not attach glasses camera: ${error.description}")
            }
    }

    private fun startSpeech(activeSession: DeviceSession) {
        speechJob?.cancel()
        activeSession.addSpeech().onSuccess { speech ->
            speechJob = lifecycleScope.launch {
                launch {
                    speech.state.collect { state ->
                        if (state == SpeechState.STARTED) showStatus("Glasses speech is listening.")
                        if (state == SpeechState.STOPPED) showStatus("Glasses speech stopped.")
                    }
                }
                launch {
                    speech.transcriptions.collect { result ->
                        if (result?.isFinal == true) {
                            val spokenQuestion = result.text.trim()
                            if (spokenQuestion.isNotEmpty() && handsFreeSwitch.isChecked && !isAsking && !isSpeaking) {
                                questionField.setText(spokenQuestion)
                                askWithPhoto(spokenQuestion)
                            }
                        }
                    }
                }
            }
            speech.start().onFailure { error, _ -> showStatus("Could not start glasses speech: ${error.description}") }
        }.onFailure { error, _ -> showStatus("Could not attach glasses speech: ${error.description}") }
    }

    private fun askWithPhoto(question: String) {
        if (question.isBlank()) {
            showStatus("Enter or speak a question first.")
            return
        }
        if (!cameraReady) {
            if (handsFreeSwitch.isChecked && session != null) {
                pendingQuestion = question
                showStatus("Question heard; waiting for the glasses camera to become ready…")
            } else {
                showStatus("Connect the glasses and wait until the camera is ready.")
            }
            return
        }
        if (isAsking) return
        val baseUrl = backendUrlField.text.toString().trim().trimEnd('/')
        if (!baseUrl.startsWith("https://")) {
            showStatus("Set the backend to its public HTTPS URL first.")
            return
        }
        isAsking = true
        showStatus("Capturing a photo and asking RAG-VR-AI…")
        lifecycleScope.launch {
            if (session == null) {
                isAsking = false
                showStatus("The glasses session ended. Reconnect and try again.")
                return@launch
            }
            val cameraResult = runCatching {
                val camera = getActiveCamera()
                camera.stream.capturePhoto()
            }.getOrElse {
                isAsking = false
                showStatus("Photo capture failed: ${it.message ?: "unknown error"}")
                return@launch
            }
            cameraResult.onSuccess { photo: PhotoData ->
                runCatching {
                    val api = RagApiClient(baseUrl, tokenField.text.toString())
                    api.askAboutPhoto(question, photo)
                }.onSuccess { answer ->
                    answerView.text = answer
                    if (ttsReady) {
                        isSpeaking = true
                        val result = tts?.speak(answer.take(3500), TextToSpeech.QUEUE_FLUSH, null, "ragvr-answer")
                        if (result == TextToSpeech.ERROR) isSpeaking = false
                    }
                    showStatus("Answer received.")
                }.onFailure { error ->
                    answerView.text = "Request failed: ${error.message ?: "unknown error"}"
                    showStatus("RAG request failed.")
                }
                isAsking = false
            }.onFailure { error, _ ->
                isAsking = false
                showStatus("Photo capture failed: ${error.description}")
            }
        }
    }

    private fun getActiveCamera() = activeCamera
        ?: throw IllegalStateException("The glasses camera is not ready.")

    private var activeCamera: com.meta.wearable.dat.camera.Camera? = null

    private fun saveBackendUrl() {
        val url = backendUrlField.text.toString().trim().trimEnd('/')
        if (!url.startsWith("https://")) {
            showStatus("Enter a public HTTPS backend URL.")
            return
        }
        getSharedPreferences("ragvr", MODE_PRIVATE).edit().putString("backend_url", url).apply()
        showStatus("Backend URL saved on this phone.")
    }

    private fun checkBackend() {
        val url = backendUrlField.text.toString().trim().trimEnd('/')
        if (!url.startsWith("https://")) {
            showStatus("Enter a public HTTPS backend URL.")
            return
        }
        lifecycleScope.launch {
            runCatching { RagApiClient(url, "").checkHealth() }
                .onSuccess(::showStatus)
                .onFailure { error -> showStatus("Backend check failed: ${error.message ?: "network error"}") }
        }
    }

    private fun disconnectGlasses() {
        speechJob?.cancel()
        speechJob = null
        activeCamera?.stop()
        activeCamera = null
        cameraReady = false
        cameraStartRequested = false
        pendingQuestion = null
        session?.stop()
        session = null
        showStatus("Glasses disconnected.")
    }

    private fun showStatus(message: String) {
        if (::statusView.isInitialized) statusView.post { statusView.text = message }
    }

    override fun onInit(status: Int) {
        if (status == TextToSpeech.SUCCESS) {
            ttsReady = true
            tts?.language = Locale.getDefault()
            tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) { isSpeaking = true }
                override fun onDone(utteranceId: String?) { isSpeaking = false }
                @Deprecated("Deprecated in Java")
                override fun onError(utteranceId: String?) { isSpeaking = false }
                override fun onError(utteranceId: String?, errorCode: Int) { isSpeaking = false }
            })
        }
    }

    override fun onDestroy() {
        disconnectGlasses()
        tts?.shutdown()
        tts = null
        super.onDestroy()
    }

    private fun label(text: String, size: Int, bold: Boolean = false) = TextView(this).apply {
        this.text = text
        textSize = size.toFloat()
        if (bold) setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dp(5), 0, dp(5))
    }

    private fun section(text: String) = label(text, 18, true).apply { setPadding(0, dp(18), 0, dp(4)) }

    private fun edit(hintText: String, type: Int) = EditText(this).apply {
        hint = hintText
        inputType = type
        textSize = 16f
        setPadding(dp(10), dp(8), dp(10), dp(8))
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            bottomMargin = dp(8)
        }
    }

    private fun button(text: String, action: () -> Unit) = Button(this).apply {
        this.text = text
        setOnClickListener { action() }
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            bottomMargin = dp(6)
        }
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
}
