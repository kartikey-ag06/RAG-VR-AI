package ai.ragvr.companion

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import com.meta.wearable.dat.camera.types.PhotoData
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.nio.ByteBuffer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** Calls the RAG-VR-AI v1 API. The API token is supplied at runtime and is never persisted. */
class RagApiClient(
    private val baseUrl: String,
    private val userToken: String,
) {
    suspend fun checkHealth(): String = withContext(Dispatchers.IO) {
        val connection = (URL("${baseUrl.trimEnd('/')}/api/v1/health").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 10_000
            readTimeout = 15_000
        }
        try {
            val statusCode = connection.responseCode
            val responseStream = if (statusCode in 200..299) connection.inputStream else connection.errorStream
            val response = responseStream?.bufferedReader()?.use { it.readText() }.orEmpty()
            if (statusCode !in 200..299) throw IllegalStateException("RAG server returned HTTP $statusCode")
            val health = JSONObject(response)
            val docCount = health.optInt("documents", -1)
            if (docCount >= 0) "Backend online · $docCount documents available" else "Backend online"
        } finally {
            connection.disconnect()
        }
    }

    suspend fun askAboutPhoto(question: String, photo: PhotoData): String = withContext(Dispatchers.IO) {
        val bitmap = photo.toBitmap()
        try {
            val jpeg = bitmap.toSmallJpeg()
            val dataUrl = "data:image/jpeg;base64," + Base64.encodeToString(jpeg, Base64.NO_WRAP)
            postScan(question, dataUrl)
        } finally {
            bitmap.recycle()
        }
    }

    private fun postScan(question: String, dataUrl: String): String {
        val endpoint = URL("${baseUrl.trimEnd('/')}/api/v1/scan")
        val connection = (endpoint.openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 15_000
            readTimeout = 90_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            if (userToken.isNotBlank()) setRequestProperty("X-VR-Token", userToken)
        }

        try {
            val body = JSONObject()
                .put("image", dataUrl)
                .put("question", question)
                .put("style", "spoken")
                .toString()
                .toByteArray(Charsets.UTF_8)
            connection.outputStream.use { it.write(body) }
            val statusCode = connection.responseCode
            val responseStream = if (statusCode in 200..299) connection.inputStream else connection.errorStream
            val response = responseStream?.bufferedReader()?.use { it.readText() }.orEmpty()
            if (statusCode !in 200..299) {
                val detail = runCatching {
                    val error = JSONObject(response)
                    error.optString("detail").ifBlank { error.optString("error") }
                }.getOrNull()
                throw IllegalStateException(detail?.takeIf(String::isNotBlank) ?: "RAG server returned HTTP $statusCode")
            }

            val json = JSONObject(response)
            val answer = json.optString("answer").ifBlank {
                json.optString("message").ifBlank { "The server returned no answer." }
            }
            val citations = json.optJSONArray("citations")
            if (citations == null || citations.length() == 0) answer else {
                val sources = (0 until citations.length()).mapNotNull { index ->
                    val citation = citations.optJSONObject(index) ?: return@mapNotNull null
                    val title = citation.optString("title").ifBlank {
                        citation.optString("document").ifBlank { citation.optString("filename") }
                    }
                    val page = citation.optString("page").takeIf(String::isNotBlank)
                    if (title.isBlank()) null else if (page != null) "$title, page $page" else title
                }.distinct()
                if (sources.isEmpty()) answer else "$answer\n\nSources: ${sources.joinToString("; ")}"
            }
        } finally {
            connection.disconnect()
        }
    }

    private fun PhotoData.toBitmap(): Bitmap = when (this) {
        is PhotoData.Bitmap -> bitmap.copy(Bitmap.Config.ARGB_8888, false)
            ?: throw IllegalStateException("The captured bitmap could not be copied.")
        is PhotoData.HEIC -> {
            val source = data.duplicate().apply { rewind() }
            val bytes = ByteArray(source.remaining()).also(source::get)
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                ?: throw IllegalStateException("The captured HEIC photo could not be decoded on this phone.")
        }
    }

    /** Keep the JSON request below the backend's documented 1 MB request limit. */
    private fun Bitmap.toSmallJpeg(): ByteArray {
        val maxBytes = 600 * 1024
        var scale = minOf(1f, 1400f / maxOf(width, height))
        while (scale >= 0.25f) {
            val scaled = if (scale < 0.999f) {
                Bitmap.createScaledBitmap(this, (width * scale).toInt().coerceAtLeast(1), (height * scale).toInt().coerceAtLeast(1), true)
            } else this
            try {
                for (quality in listOf(82, 72, 62, 52)) {
                    val output = ByteArrayOutputStream()
                    scaled.compress(Bitmap.CompressFormat.JPEG, quality, output)
                    val result = output.toByteArray()
                    if (result.size <= maxBytes) return result
                }
            } finally {
                if (scaled !== this) scaled.recycle()
            }
            scale *= 0.75f
        }
        throw IllegalStateException("Could not compress the glasses photo small enough to send.")
    }
}
