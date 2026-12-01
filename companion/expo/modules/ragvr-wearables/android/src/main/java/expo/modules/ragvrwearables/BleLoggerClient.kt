package expo.modules.ragvrwearables

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothManager
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.content.Context
import android.os.Handler
import android.os.Looper
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean

/** Generic BLE transport. The warehouse supplies the logger service/characteristic UUIDs. */
internal class BleLoggerClient(context: Context) {
  private val context = context.applicationContext
  private val manager = this.context.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
  private val handler = Handler(Looper.getMainLooper())

  @SuppressLint("MissingPermission")
  fun scan(onComplete: (List<Map<String, Any>>) -> Unit) {
    val scanner = manager.adapter?.bluetoothLeScanner ?: throw IllegalStateException("Bluetooth is off or unavailable.")
    val devices = ConcurrentHashMap<String, Map<String, Any>>()
    val completed = AtomicBoolean(false)
    val callback = object : ScanCallback() {
      override fun onScanResult(callbackType: Int, result: ScanResult) {
        val device = result.device
        devices[device.address] = mapOf("address" to device.address,
          "name" to (device.name ?: result.scanRecord?.deviceName ?: "BLE logger"), "rssi" to result.rssi)
      }
      override fun onScanFailed(errorCode: Int) {
        if (completed.compareAndSet(false, true)) onComplete(emptyList())
      }
    }
    scanner.startScan(callback)
    handler.postDelayed({
      if (!completed.compareAndSet(false, true)) return@postDelayed
      try { scanner.stopScan(callback) } catch (_: SecurityException) { }
      onComplete(devices.values.sortedBy { it["name"].toString() })
    }, 10_000)
  }

  @SuppressLint("MissingPermission")
  fun read(address: String, serviceId: String, characteristicId: String, onComplete: (Result<String>) -> Unit) {
    val serviceUuid = UUID.fromString(serviceId)
    val characteristicUuid = UUID.fromString(characteristicId)
    val device = manager.adapter?.getRemoteDevice(address) ?: throw IllegalStateException("Bluetooth is unavailable.")
    val finished = AtomicBoolean(false)
    var gatt: BluetoothGatt? = null
    fun finish(result: Result<String>) {
      if (!finished.compareAndSet(false, true)) return
      handler.removeCallbacksAndMessages(finished)
      try { gatt?.disconnect(); gatt?.close() } catch (_: SecurityException) { }
      onComplete(result)
    }
    val callback = object : BluetoothGattCallback() {
      override fun onConnectionStateChange(current: BluetoothGatt, status: Int, newState: Int) {
        if (status != BluetoothGatt.GATT_SUCCESS) { finish(Result.failure(IllegalStateException("Logger connection failed ($status)."))); return }
        if (newState == BluetoothProfile.STATE_CONNECTED) current.discoverServices()
        else if (newState == BluetoothProfile.STATE_DISCONNECTED) finish(Result.failure(IllegalStateException("Logger disconnected.")))
      }
      override fun onServicesDiscovered(current: BluetoothGatt, status: Int) {
        if (status != BluetoothGatt.GATT_SUCCESS) { finish(Result.failure(IllegalStateException("Could not read logger services ($status)."))); return }
        val characteristic = current.getService(serviceUuid)?.getCharacteristic(characteristicUuid)
        if (characteristic == null) { finish(Result.failure(IllegalStateException("The configured logger characteristic was not found."))); return }
        if (!current.readCharacteristic(characteristic)) finish(Result.failure(IllegalStateException("Logger characteristic read could not start.")))
      }
      override fun onCharacteristicRead(current: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
        if (status == BluetoothGatt.GATT_SUCCESS) finish(Result.success(String(characteristic.value ?: byteArrayOf(), Charsets.UTF_8).trim()))
        else finish(Result.failure(IllegalStateException("Logger reading failed ($status).")))
      }
      override fun onCharacteristicRead(current: BluetoothGatt, characteristic: BluetoothGattCharacteristic, value: ByteArray, status: Int) {
        if (status == BluetoothGatt.GATT_SUCCESS) finish(Result.success(String(value, Charsets.UTF_8).trim()))
        else finish(Result.failure(IllegalStateException("Logger reading failed ($status).")))
      }
    }
    gatt = device.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE)
    handler.postDelayed({ finish(Result.failure(IllegalStateException("Logger read timed out."))) }, 15_000)
  }
}
