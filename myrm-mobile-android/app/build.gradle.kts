import org.gradle.api.tasks.testing.Test

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

val repoRoot = rootProject.projectDir.parentFile
val generatedBindings = rootProject.layout.buildDirectory.dir("generated/uniffi").get().asFile

android {
    namespace = "com.myrmagent.mobile"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.myrmagent.mobile"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    sourceSets {
        getByName("main") {
            kotlin.srcDir(generatedBindings)
        }
    }

    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
}

val hostLibName = when {
    System.getProperty("os.name").lowercase().contains("mac") -> "libmyrm_mobile_core.dylib"
    System.getProperty("os.name").lowercase().contains("win") -> "myrm_mobile_core.dll"
    else -> "libmyrm_mobile_core.so"
}
val hostLibPath = System.getenv("MYRM_MOBILE_HOST_LIB")
    ?: rootProject.layout.buildDirectory.file("generated/jni/host/$hostLibName").get().asFile.absolutePath
val pythonPath = System.getenv("MYRM_MOBILE_PYTHON")

val jnaHost by configurations.creating {
    isCanBeConsumed = false
    isCanBeResolved = true
}

dependencies {
    implementation("net.java.dev.jna:jna:5.14.0@aar")
    add("jnaHost", "net.java.dev.jna:jna:5.14.0@jar")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.9.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.8.7")
    implementation("androidx.camera:camera-core:1.4.1")
    implementation("androidx.camera:camera-camera2:1.4.1")
    implementation("androidx.camera:camera-lifecycle:1.4.1")
    implementation("androidx.camera:camera-view:1.4.1")
    implementation("com.google.zxing:core:3.5.3")
    implementation("org.commonmark:commonmark:0.24.0")
    implementation("org.commonmark:commonmark-ext-gfm-tables:0.24.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.9.0")
    // Host JVM unit tests need JNA's embedded desktop libjnidispatch; the Android AAR only ships Android ABIs.
    testRuntimeOnly(files(jnaHost))
}

afterEvaluate {
    tasks.named("preBuild") {
        dependsOn(rootProject.tasks.named("generateCoreBindings"))
    }
    tasks.withType<Test>().configureEach {
        classpath = project.files(jnaHost, classpath)
    }
}

tasks.withType<Test>().configureEach {
    systemProperty("uniffi.component.myrm_mobile_core.libraryOverride", hostLibPath)
    systemProperty("myrm.mobile.repoRoot", repoRoot.absolutePath)
    if (!pythonPath.isNullOrBlank()) {
        environment("MYRM_MOBILE_PYTHON", pythonPath)
    }
    maxHeapSize = "1g"
    testLogging {
        events("failed", "skipped")
        exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL
    }
}
