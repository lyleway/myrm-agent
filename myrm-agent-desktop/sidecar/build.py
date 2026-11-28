"""Tauri Desktop Sidecar Builder

Builds the desktop sidecar for the Tauri desktop app:
- Python Backend: PyInstaller one-folder build -> src-tauri/binaries/myrmagent-backend/

One-folder on purpose: a one-file executable unpacks its whole payload (hundreds of MB) into a temp
directory on every launch, which dominates cold-start time. The folder is shipped as a Tauri resource,
so the unpacking happens once, at install time.

[INPUT]
- bundle_inventory::HARNESS_PACKAGE, HOOKS_DIR, write_inventory_hooks, script_data_options, exclude_options,
  installed_package_dir, installed_monty_worker, monty_options, monty_worker_name, winpty_options (POS: what the bundle
  must contain and which channel SDKs stay out)
- bundle_verify.py (POS: post-build gate that reads the finished bundle back; run as a subprocess)
- stdio_runtime_hook.py, gc_runtime_hook.py, monty_runtime_hook.py (POS: runtime hooks for the standard streams, the
  boot's cycle GC and the location of the script sandbox's worker)
- The server's `app/main.py`, its SERVER_DATA files and shared/config/provider_legacy_remap.json (POS: the entry
  script and the data shipped beside it)

[OUTPUT]
- main, build_backend: build the one-folder bundle at src-tauri/binaries/myrmagent-backend/
- pyinstaller_command: the PyInstaller invocation, composed without running it

[POS]
Sidecar build entry: composes the PyInstaller command from the inventory, data, runtime hooks and exclusions, runs it,
then verifies the finished bundle.
"""

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

from bundle_inventory import (
    HARNESS_PACKAGE,
    HOOKS_DIR,
    exclude_options,
    installed_monty_worker,
    installed_package_dir,
    monty_options,
    monty_worker_name,
    script_data_options,
    winpty_options,
    write_inventory_hooks,
)

PROJECT_ROOT = Path(__file__).parent.parent.parent
SERVER_ROOT = PROJECT_ROOT / "myrm-agent-server"
HARNESS_ROOT = PROJECT_ROOT / "myrm-agent-harness"
# The harness package as the checkout holds it. The build ships the installed copy (a wheel built from this one), so
# it passes that copy to `pyinstaller_command`; this one answers when only the command is looked at.
HARNESS_SOURCE_DIR = HARNESS_ROOT / "src" / HARNESS_PACKAGE
# The script sandbox's worker as the platform names it; the build passes the installed one, so this answers when only
# the command is looked at.
MONTY_WORKER_DEFAULT = Path(monty_worker_name())
OUTPUT_DIR = PROJECT_ROOT / "myrm-agent-desktop" / "src-tauri" / "binaries"
SHARED_PROVIDER_REMAP = PROJECT_ROOT / "shared" / "config" / "provider_legacy_remap.json"
STDIO_RUNTIME_HOOK = Path(__file__).parent / "stdio_runtime_hook.py"
GC_RUNTIME_HOOK = Path(__file__).parent / "gc_runtime_hook.py"
MONTY_RUNTIME_HOOK = Path(__file__).parent / "monty_runtime_hook.py"
BUNDLE_VERIFY = Path(__file__).parent / "bundle_verify.py"

# Server data that code opens by a path relative to its own module (`Path(__file__)...`), as paths under the server
# root. PyInstaller archives Python only, so each entry is a build input of its own, and a forgotten one breaks
# nothing at build or start: the endpoint that reads it answers with an empty list. The bundle mirrors the source
# layout, because that is where the code looks: a directory keeps its path, a file goes into its parent.
# tests/architecture/test_desktop_sidecar_data.py fails when a data file is neither listed here nor accounted for below.
SERVER_DATA = (
    "app/config/subagents",
    "app/channels/i18n/locales",
    "app/core/eval/fixtures",
    "app/core/integrations/catalog/data",
    "app/core/integrations/search_catalog/manifest.json",
    "assets",
)

# Server data left out of the bundle on purpose, with the reason.
SERVER_DATA_NOT_SHIPPED = {
    "app/channels/providers/whatsapp/bridge": (
        "the bridge runs `npm install` inside its own directory and starts the Node.js found on PATH; an installed "
        "app has neither a writable directory there nor a Node.js on a launcher's PATH"
    ),
    "app/startup/granian_log_config.json": (
        "the SERVER_MODE=granian launcher of run.py passes it to the granian command; an installed app starts through "
        "app/main.py and never runs granian"
    ),
}

SYSTEM = platform.system().lower()
if SYSTEM not in ("darwin", "linux", "windows"):
    raise RuntimeError(f"Unsupported platform: {SYSTEM}")

# Folder name and entry-executable stem. Must match tauri.conf.json (bundle.resources) and
# src-tauri/src/runtime/sidecar_path.rs; tests/architecture/test_desktop_sidecar_layout.py enforces it.
SIDECAR_NAME = "myrmagent-backend"
SIDECAR_DIR = OUTPUT_DIR / SIDECAR_NAME
SIDECAR_EXECUTABLE = SIDECAR_DIR / (f"{SIDECAR_NAME}.exe" if SYSTEM == "windows" else SIDECAR_NAME)

TARGET_ARCH = os.environ.get("TARGET_ARCH", platform.machine().lower())


def check_pyinstaller() -> None:
    """Ensure PyInstaller is available in the server venv."""
    server_python = _server_python()
    try:
        subprocess.run(
            [str(server_python), "-m", "PyInstaller", "--version"],
            check=True,
            capture_output=True,
        )
        print("[OK] PyInstaller is installed in server venv")
    except (subprocess.CalledProcessError, FileNotFoundError):
        print("PyInstaller not found in server venv, installing via uv pip...")
        subprocess.run(
            ["uv", "pip", "install", "pyinstaller"],
            cwd=SERVER_ROOT,
            check=True,
        )


def ensure_production_harness_wheels() -> None:
    """Sync the server venv from uv.lock, then install the in-repo harness as a wheel.

    uv.lock resolves the harness as an editable path source; the bundle ships a built wheel
    instead, so every harness dependency still comes from the lock.
    """
    print("\nInstalling server dependencies + in-repo harness wheel (desktop production venv)...")
    subprocess.run(
        [
            "uv",
            "sync",
            "--frozen",
            "--no-install-package",
            "myrm-agent-harness",
            "--all-extras",
            "--no-group",
            "dev",
            "--no-extra",
            "matrix-e2ee",
            "--no-extra",
            "voice-tts",
            "--no-extra",
            "wechat-silk",
        ],
        cwd=SERVER_ROOT,
        check=True,
    )
    with tempfile.TemporaryDirectory() as wheel_dir:
        subprocess.run(
            ["uv", "build", "--wheel", "-o", wheel_dir],
            cwd=HARNESS_ROOT,
            check=True,
        )
        wheel = next(Path(wheel_dir).glob("myrm_agent_harness-*.whl"))
        subprocess.run(
            ["uv", "pip", "install", "--no-deps", str(wheel)],
            cwd=SERVER_ROOT,
            check=True,
        )


def _server_python() -> Path:
    venv_python = SERVER_ROOT / ".venv" / "bin" / "python"
    if not venv_python.exists():
        venv_python = SERVER_ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_python.exists():
        raise FileNotFoundError(
            f"Server venv not found under {SERVER_ROOT / '.venv'}. Run: cd myrm-agent-server && uv sync"
        )
    return venv_python


def _server_data_options(data_sep: str) -> list[str]:
    """`--add-data` options that place every SERVER_DATA entry at its own relative path inside the bundle."""
    options: list[str] = []
    for relative in SERVER_DATA:
        source = SERVER_ROOT / relative
        destination = relative if source.is_dir() else str(PurePosixPath(relative).parent)
        options += ["--add-data", f"{source}{data_sep}{destination}"]
    return options


def pyinstaller_command(
    server_python: Path,
    work_dir: Path,
    harness_dir: Path = HARNESS_SOURCE_DIR,
    monty_worker: Path = MONTY_WORKER_DEFAULT,
) -> list[str]:
    """PyInstaller invocation that writes the one-folder bundle to SIDECAR_DIR.

    First-party modules are not left to the import scan: the hooks that `write_inventory_hooks` puts in
    `work_dir / HOOKS_DIR` list every one of them. `harness_dir` is the harness package the bundle ships and
    `monty_worker` the script sandbox's worker executable; the defaults answer when only the command is looked at.
    """
    data_sep = ";" if SYSTEM == "windows" else ":"
    cmd = [
        str(server_python),
        "-m",
        "PyInstaller",
        str(SERVER_ROOT / "app" / "main.py"),
        "--name", SIDECAR_NAME,
        "--onedir",
        "--clean",
        "--noconfirm",
        "--hidden-import", "uvicorn",
        "--hidden-import", "fastapi",
        "--hidden-import", "sqlalchemy",
        "--hidden-import", "qdrant_client",
        # Puts the harness package into the build, which is what runs its inventory hook.
        "--hidden-import", HARNESS_PACKAGE,
        "--additional-hooks-dir", str(work_dir / HOOKS_DIR),
        "--collect-data", "tiktoken",
        "--collect-submodules", "tiktoken",
        "--collect-submodules", "tiktoken_ext",
        "--hidden-import", "tiktoken_ext.openai_public",
        "--collect-data", HARNESS_PACKAGE,
        *_server_data_options(data_sep),
        *script_data_options(harness_dir, data_sep),
        *monty_options(monty_worker, data_sep),
        *winpty_options(),
        "--add-data", f"{SHARED_PROVIDER_REMAP}{data_sep}shared/config",
        "--exclude-module", "matplotlib",
        "--exclude-module", "tkinter",
        "--exclude-module", "PyQt5",
        *exclude_options(),
        "--runtime-hook", str(STDIO_RUNTIME_HOOK),
        "--runtime-hook", str(GC_RUNTIME_HOOK),
        "--runtime-hook", str(MONTY_RUNTIME_HOOK),
        "--distpath", str(OUTPUT_DIR),
        "--workpath", str(work_dir / "build"),
        "--specpath", str(work_dir),
    ]
    if SYSTEM == "windows":
        cmd.append("--noconsole")
    return cmd


def _verify_bundle(server_python: Path, harness_dir: Path) -> None:
    """Read the finished bundle back: PyInstaller reports a hidden import it cannot resolve as a warning and builds on."""
    command = [
        str(server_python),
        str(BUNDLE_VERIFY),
        "--executable", str(SIDECAR_EXECUTABLE),
        "--server-app", str(SERVER_ROOT / "app"),
        "--harness-dir", str(harness_dir),
    ]
    if subprocess.run(command, check=False).returncode != 0:
        print("\n[ERROR] The bundle check failed (see above): the bundle is incomplete, or it could not be read")
        sys.exit(1)


def _assert_macos_architecture(executable: Path) -> None:
    """PyInstaller cannot cross-compile: the bundle takes the architecture of the build Python."""
    expected = "arm64" if TARGET_ARCH in ("arm64", "aarch64") else "x86_64"
    archs = subprocess.run(
        ["lipo", "-archs", str(executable)], check=True, capture_output=True, text=True
    ).stdout.split()
    if archs != [expected]:
        raise RuntimeError(
            f"Sidecar architecture {archs} does not match TARGET_ARCH={expected}. "
            "Build it with a Python interpreter of the target architecture."
        )


def build_backend(*, skip_harness_install: bool = False) -> None:
    """Build the Python backend into the one-folder sidecar bundle via PyInstaller."""
    print("\n" + "=" * 60)
    print("Building Python Backend Sidecar")
    print("=" * 60)

    if not skip_harness_install:
        ensure_production_harness_wheels()

    main_script = SERVER_ROOT / "app" / "main.py"
    if not main_script.exists():
        raise FileNotFoundError(f"Main script not found: {main_script}")
    if not SHARED_PROVIDER_REMAP.is_file():
        raise FileNotFoundError(f"Missing cross-end provider remap artifact: {SHARED_PROVIDER_REMAP}")
    server_python = _server_python()
    # The bundle ships the harness the venv has installed (a wheel built from the checkout), not the checkout itself.
    harness_dir = installed_package_dir(server_python, HARNESS_PACKAGE)
    monty_worker = installed_monty_worker(server_python)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    # Start from nothing at the target path (directory, file or symlink) so no file of an earlier build survives.
    if SIDECAR_DIR.is_dir() and not SIDECAR_DIR.is_symlink():
        shutil.rmtree(SIDECAR_DIR)
    else:
        SIDECAR_DIR.unlink(missing_ok=True)

    # Work files stay outside OUTPUT_DIR: everything under it is shipped or ignored by git, never scratch.
    with tempfile.TemporaryDirectory(prefix="myrm-sidecar-build-") as work_dir:
        write_inventory_hooks(Path(work_dir) / HOOKS_DIR, SERVER_ROOT / "app", harness_dir)
        cmd = pyinstaller_command(server_python, Path(work_dir), harness_dir, monty_worker)
        print("\nRunning PyInstaller...")
        print(f"Command: {' '.join(cmd)}\n")
        result = subprocess.run(cmd, cwd=SERVER_ROOT, check=False)

    if result.returncode != 0:
        print(f"\n[ERROR] Build failed with exit code {result.returncode}")
        sys.exit(1)
    if not SIDECAR_EXECUTABLE.is_file():
        print(f"\n[ERROR] Output executable not found: {SIDECAR_EXECUTABLE}")
        sys.exit(1)
    _verify_bundle(server_python, harness_dir)

    if SYSTEM != "windows":
        # The entry point must be executable for every user of the install.
        SIDECAR_EXECUTABLE.chmod(0o755)
    if SYSTEM == "darwin":
        _assert_macos_architecture(SIDECAR_EXECUTABLE)

    size_mb = sum(f.stat().st_size for f in SIDECAR_DIR.rglob("*") if f.is_file()) / (1024 * 1024)
    print("\n[OK] Build successful!")
    print(f"Output: {SIDECAR_DIR}")
    print(f"Size: {size_mb:.2f} MB")


def main() -> None:
    print("MyrmAgent - Sidecar Builder")
    print(f"Platform: {SYSTEM} ({TARGET_ARCH})\n")

    ensure_production_harness_wheels()
    check_pyinstaller()
    build_backend(skip_harness_install=True)

    print("\n" + "=" * 60)
    print("[OK] Sidecar build complete!")
    print("=" * 60)
    print(f"\nBackend: {SIDECAR_DIR}")
    print("\nNext: cd myrm-agent-desktop && python scripts/fetch_node_runtime.py && cargo tauri build")


if __name__ == "__main__":
    main()
