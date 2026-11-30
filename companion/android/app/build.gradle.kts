import java.util.Properties

plugins {
    id("com.android.application")
}

val localProperties = Properties().apply {
    rootProject.file("local.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) }
}
val wearablesApplicationId = localProperties.getProperty("mwdat_application_id", "0")
val wearablesClientToken = localProperties.getProperty("mwdat_client_token", "0")

android {
    namespace = "ai.ragvr.companion"
    compileSdk = 36

    defaultConfig {
        applicationId = "ai.ragvr.companion"
        minSdk = 31
        targetSdk = 36
        versionCode = 1
        versionName = "1.0.0"
        manifestPlaceholders["mwdat_application_id"] = wearablesApplicationId
        manifestPlaceholders["mwdat_client_token"] = wearablesClientToken
    }
}

dependencies {
    implementation("androidx.activity:activity-ktx:1.11.0")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.9.4")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")

    implementation("com.meta.wearable:mwdat-core:1.1.0")
    implementation("com.meta.wearable:mwdat-camera:1.1.0")
    implementation("com.meta.wearable:mwdat-speech:1.1.0")
}
