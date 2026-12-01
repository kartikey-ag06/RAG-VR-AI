package expo.modules.ragvrwearables

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONArray
import org.json.JSONObject

/** Encrypted durable storage for queued headset inspections and the prepared PO snapshot. */
internal class OfflineQueueStore(context: Context) : SQLiteOpenHelper(context, "ragvr-cold-chain.db", null, 1) {
  override fun onCreate(db: SQLiteDatabase) {
    db.execSQL("CREATE TABLE queue (item_id TEXT PRIMARY KEY NOT NULL, order_id TEXT NOT NULL, kind TEXT NOT NULL, created_at INTEGER NOT NULL, iv BLOB NOT NULL, ciphertext BLOB NOT NULL)")
  }

  override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

  fun saveInspection(payload: String): Boolean {
    val json = JSONObject(payload)
    val orderId = json.getString("order_id")
    val itemId = json.getJSONObject("frame").getString("id")
    save(itemId, orderId, "inspection", payload)
    return true
  }

  fun listInspections(orderId: String): String {
    val result = JSONArray()
    readableDatabase.query("queue", arrayOf("iv", "ciphertext"), "order_id=? AND kind='inspection'",
      arrayOf(orderId), null, null, "created_at ASC").use { cursor ->
      while (cursor.moveToNext()) result.put(JSONObject(decrypt(cursor.getBlob(0), cursor.getBlob(1))))
    }
    return result.toString()
  }

  fun removeInspection(id: String): Boolean = writableDatabase.delete("queue", "item_id=? AND kind='inspection'", arrayOf(id)) > 0

  fun saveContext(orderId: String, payload: String): Boolean {
    save("context:$orderId", orderId, "context", payload)
    return true
  }

  fun getContext(orderId: String): String? {
    readableDatabase.query("queue", arrayOf("iv", "ciphertext"), "item_id=? AND kind='context'",
      arrayOf("context:$orderId"), null, null, null).use { cursor ->
      if (!cursor.moveToFirst()) return null
      return decrypt(cursor.getBlob(0), cursor.getBlob(1))
    }
  }

  private fun save(itemId: String, orderId: String, kind: String, payload: String) {
    val (iv, ciphertext) = encrypt(payload)
    val values = ContentValues().apply {
      put("item_id", itemId); put("order_id", orderId); put("kind", kind)
      put("created_at", System.currentTimeMillis()); put("iv", iv); put("ciphertext", ciphertext)
    }
    writableDatabase.insertWithOnConflict("queue", null, values, SQLiteDatabase.CONFLICT_REPLACE)
  }

  private fun encrypt(plain: String): Pair<ByteArray, ByteArray> {
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.ENCRYPT_MODE, encryptionKey())
    return cipher.iv to cipher.doFinal(plain.toByteArray(Charsets.UTF_8))
  }

  private fun decrypt(iv: ByteArray, ciphertext: ByteArray): String {
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.DECRYPT_MODE, encryptionKey(), GCMParameterSpec(128, iv))
    return cipher.doFinal(ciphertext).toString(Charsets.UTF_8)
  }

  private fun encryptionKey(): SecretKey {
    val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    val alias = "ragvr.cold-chain.offline.v1"
    (store.getKey(alias, null) as? SecretKey)?.let { return it }
    return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
      init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
        .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
        .setRandomizedEncryptionRequired(true).build())
      generateKey()
    }
  }
}
