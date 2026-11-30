package ai.ragvr.companion

import android.app.Application
import android.util.Log
import com.meta.wearable.dat.core.Wearables

class RagWearablesApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        Wearables.initialize(this).onFailure { error, _ ->
            Log.e(TAG, "Wearables toolkit initialization failed: ${error.description}")
        }
    }

    private companion object {
        const val TAG = "RagWearables"
    }
}
