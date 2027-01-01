#!/usr/bin/env bash
# Builds the shared Rust protocol core for Android and/or the host JVM, and generates UniFFI Kotlin bindings.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$ANDROID_ROOT/.." && pwd)"
CORE_DIR="$REPO_ROOT/myrm-mobile-core"
HOST_TARGET_DIR="$ANDROID_ROOT/build/mobile-core-host"
ANDROID_TARGET_DIR="$ANDROID_ROOT/build/mobile-core-android"
BINDINGS_OUT="$ANDROID_ROOT/build/generated/uniffi"
HOST_LIB_DIR="$ANDROID_ROOT/build/generated/jni/host"
JNI_LIBS_OUT="$ANDROID_ROOT/app/src/main/jniLibs"

mode="${1:-host}"

detect_host_lib() {
  local candidate
  for candidate in \
    "$HOST_TARGET_DIR/debug/libmyrm_mobile_core.so" \
    "$HOST_TARGET_DIR/debug/libmyrm_mobile_core.dylib" \
    "$HOST_TARGET_DIR/debug/myrm_mobile_core.dll"; do
    if [[ -f "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

build_host() {
  mkdir -p "$HOST_TARGET_DIR" "$BINDINGS_OUT" "$HOST_LIB_DIR"
  CARGO_TARGET_DIR="$HOST_TARGET_DIR" cargo build --locked --features uniffi-cli \
    --manifest-path "$CORE_DIR/Cargo.toml"
  local host_lib bindgen
  host_lib="$(detect_host_lib)" || {
    echo "error: host libmyrm_mobile_core library not found under $HOST_TARGET_DIR/debug" >&2
    exit 1
  }
  bindgen="$HOST_TARGET_DIR/debug/uniffi-bindgen"
  (
    cd "$CORE_DIR"
    "$bindgen" generate --library "$host_lib" --language kotlin \
      --out-dir "$BINDINGS_OUT" --no-format
  )
  cp "$host_lib" "$HOST_LIB_DIR/$(basename "$host_lib")"
  echo "host core ready: $HOST_LIB_DIR/$(basename "$host_lib")"
  echo "kotlin bindings ready: $BINDINGS_OUT/uniffi/myrm_mobile_core/myrm_mobile_core.kt"
}

build_android() {
  if ! command -v cargo-ndk >/dev/null 2>&1; then
    echo "error: cargo-ndk is not installed (cargo install cargo-ndk --locked)" >&2
    exit 1
  fi
  if [[ -z "${ANDROID_NDK_HOME:-${ANDROID_NDK_ROOT:-}}" && -z "${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}" ]]; then
    echo "error: ANDROID_NDK_HOME / ANDROID_HOME is not set" >&2
    exit 1
  fi
  mkdir -p "$JNI_LIBS_OUT" "$ANDROID_TARGET_DIR"
  CARGO_TARGET_DIR="$ANDROID_TARGET_DIR" cargo ndk -t arm64-v8a -o "$JNI_LIBS_OUT" \
    build --locked --release --manifest-path "$CORE_DIR/Cargo.toml"
  test -s "$JNI_LIBS_OUT/arm64-v8a/libmyrm_mobile_core.so"
  echo "android core ready: $JNI_LIBS_OUT/arm64-v8a/libmyrm_mobile_core.so"
}

case "$mode" in
  host)
    build_host
    ;;
  android)
    build_android
    ;;
  all)
    build_host
    build_android
    ;;
  *)
    echo "usage: $0 [host|android|all]" >&2
    exit 64
    ;;
esac
