import org.gradle.api.tasks.Exec

plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.serialization") version "2.0.21" apply false
}

val repoRoot = rootProject.projectDir.parentFile

val generateCoreBindings by tasks.registering(Exec::class) {
    group = "myrm"
    description = "Build host libmyrm_mobile_core and generate UniFFI Kotlin bindings"
    workingDir = rootProject.projectDir
    commandLine("bash", "scripts/build-mobile-core.sh", "host")
    inputs.files(
        fileTree(repoRoot.resolve("myrm-mobile-core/src")),
        repoRoot.resolve("myrm-mobile-core/Cargo.toml"),
        repoRoot.resolve("myrm-mobile-core/Cargo.lock"),
        rootProject.projectDir.resolve("scripts/build-mobile-core.sh"),
    )
    outputs.dir(rootProject.layout.buildDirectory.dir("generated"))
}
