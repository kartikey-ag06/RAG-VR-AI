package expo.modules.ragvrwearables

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.MessageDigest
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.UUID

internal object ReceivingFrameSigner {
  private const val ALIAS = "ragvr.cold-chain.meta-receiving.v1"

  @Synchronized
  private fun key(): KeyStore.PrivateKeyEntry {
    val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    if (!store.containsAlias(ALIAS)) {
      KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore").apply {
        initialize(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
          .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
          .setDigests(KeyProperties.DIGEST_SHA256)
          .build())
        generateKeyPair()
      }
    }
    return store.getEntry(ALIAS, null) as KeyStore.PrivateKeyEntry
  }

  fun publicKey(): String = Base64.encodeToString(key().certificate.publicKey.encoded, Base64.NO_WRAP)

  fun sign(orderId: String, sessionId: String, palletId: String, jpeg: String): Map<String, String> {
    val session = UUID.fromString(sessionId).toString()
    val frame = UUID.randomUUID().toString()
    val digest = MessageDigest.getInstance("SHA-256").digest(jpeg.toByteArray()).joinToString("") {
      (it.toInt() and 0xff).toString(16).padStart(2, '0')
    }
    val message = listOf("cold-chain:headset-frame:v1", UUID.fromString(orderId).toString(), session,
      palletId, frame, digest).joinToString("\n").toByteArray()
    val signature = Signature.getInstance("SHA256withECDSA").apply {
      initSign(key().privateKey)
      update(message)
    }.sign()
    return mapOf("id" to frame, "session_id" to session, "source" to "GLASSES_COMPANION",
      "jpeg" to jpeg, "signature" to Base64.encodeToString(signature, Base64.NO_WRAP))
  }
}
