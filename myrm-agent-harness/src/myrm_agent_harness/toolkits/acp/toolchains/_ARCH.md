# toolchains/

## Overview
Isolated portable toolchain manager for external CLI agents (Node.js download, npm CLI install) without polluting the host OS environment.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports TOOLCHAIN_DIR_ENV, IsolatedToolchainManager, ToolchainError, managed_install_supported, toolchain_base_dir, toolchain_bin_dir and toolchain_node_bin | — |
| manager.py | Core | IsolatedToolchainManager — download the portable Node (`NODE_VERSION`, a line that reads `NODE_USE_SYSTEM_CA`) and install CLI binaries under `toolchain_base_dir()`: `$MYRM_TOOLCHAIN_DIR` when a host names one, else `~/.myrm-agent/toolchains`, read on every call so the installer, `toolkits/acp/core/backend_detector.py` and the launch environment always agree. The packages an agent is installed from are its `DriverSpec.install_packages` (the engine's own package, then its adapter's pinned release when the contract names one), `_verify_installed` also checks the adapter executable is in `bin`, and only the exact backend name is installed (the name is also the file name under `bin`, so a path or an extension that names the same agent is refused as unknown). An install ends in a CLI that answers `--version` or in a `ToolchainError` that says what failed (an `Error:` line in a progress stream is gone): one install at a time per directory through a kernel `flock` (a killed installer leaves no lock; a waiter gives up after 10 minutes), a download that stalls for 60 s or runs past 15 minutes stops, npm runs in its own process group with a 15-minute limit and is stopped with everything it started when the stream is closed. npm follows the user's own network setup: it gets the core environment plus `npm_config_*` variables (registry, proxy) and reads `~/.npmrc`; no registry is passed, so the default is the official one. The npm child gets `NODE_USE_SYSTEM_CA=1` through `infra/tls_compat.py::with_node_system_ca` while enterprise network compatibility is on. `managed_install_supported()` says whether this host is one the manager can install on (macOS and Linux, where the portable Node and the `flock` exist; on any other host an install ends in a `ToolchainError`, so a host that lists installable agents asks it first). `toolchain_node_bin(command)` names the managed Node for a CLI this manager installed: such a CLI starts with `#!/usr/bin/env node`, so `auth/launch_env.py::cli_base_env` puts that Node first on its PATH and it runs on a host with no Node of its own; the whole path (the Node from nodejs.org, npm, `--version`, the detector finding the result) runs for real on Linux and macOS in `tests/toolkits/acp/test_real_toolchain_install.py` | ✅ |

## Module Dependencies

- Stdlib + asyncio, `toolkits/acp/drivers` (which package installs which agent), `core/security/process_env` (npm environment), `core/security/bounded_communicate` (the post-install `--version`, output capped) and `utils/os_compat` (process groups) and `utils/file_lock` (the install lock, which imports on every platform; a Windows host is refused by the OS check in `install_backend`, before the lock is taken)
- Used by `toolkits/acp/` runtime backends and `toolkits/acp/core/backend_detector.py`

## Division vs toolkits/acp/

| Package | Responsibility |
|---------|----------------|
| `toolkits/acp/` | ACP delegation: runtime, drivers, auth, permission |
| `toolchains/` | Isolated Node/npm environment for CLI-based ACP backends |
