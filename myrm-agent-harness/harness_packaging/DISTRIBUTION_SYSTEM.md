# Distribution System

## Design Goal

Publish `myrm-agent-harness` to PyPI as a **dual-wheel package** that third-party frameworks can import and extend: a release wheel (public API readable, manifest-declared modules stripped) plus per-platform core wheels carrying the Nuitka-compiled modules. The complete source is MIT-licensed and published in the GitHub repository.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  Consumer (myrm-agent-server / third-party framework)       │
│  from myrm_agent_harness.api import create_skill_agent      │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────▼──────────────────────────────────┐
│  myrm-agent-harness (release wheel)                           │
│  ├── api/*.py          ← public, readable                   │
│  └── agent/.../*.py    ← stripped for manifest modules      │
└──────────────────────────┬──────────────────────────────────┘
                           │ pip install [compiled-core]
┌──────────────────────────▼──────────────────────────────────┐
│  myrm-agent-harness-core-{platform} (platform wheel)        │
│  └── myrm_agent_harness/**/**.cpython-313-*.so              │
└─────────────────────────────────────────────────────────────┘
```

## Core Components

| Component | Path | Role |
|-----------|------|------|
| Public API | `src/myrm_agent_harness/api/` | Stable import surface (factory, Protocol, DTO, `hooks`, `skills`) |
| Core manifest | `harness_packaging/core_manifest.yaml` | Modules compiled to native extensions |
| Platform detection | `harness_packaging/platforms.py` | Eight supported platform keys (incl. linux-*-musl), each naming its CPU |
| Native architecture | `harness_packaging/native_arch.py` | Reads the CPU from a compiled binary's Mach-O / ELF / PE header |
| Metadata codegen | `scripts/sync_distribution_metadata.py` | Generate `runtime/install_guard/_generated/core_ip_manifest.py`, `platform.py` + sync compiled-core pins |
| Core build | `scripts/build_core.py` | Nuitka `--module` + static hatch `force-include` wheel + inline artifact verify; exits before compiling when the platform key's CPU is not the host's |
| Release build | `scripts/build_release_wheel.py` | `uv build --wheel` + `finalize_stripped_release_wheel` (strip + verify) |
| Browser data assets | `pyproject.toml` `[tool.hatch.build.targets.wheel.force-include]` | Ships `toolkits/browser/assets/ad_domains.txt` in release wheel (guard: `tests/architecture/test_wheel_browser_assets.py`) |
| Production assemble | `harness_packaging/assemble.py` | Core + release via same finalize helper + optional `--install` |
| Post-install verify | `src/myrm_agent_harness/runtime/install_guard/verify.py` | Console script `verify-harness-distribution` |
| Wheel artifact gate | `harness_packaging/integrity.py` + `release.py::finalize_stripped_release_wheel` | Zip scan: no manifest `.py` / debug maps in release; compiled-only core whose binaries hold the CPU of the stamped platform key; inline at all build entrypoints |
| Install guard probe | `src/myrm_agent_harness/runtime/install_guard/probe.py` | `source` vs `compiled` + fail-closed + version + platform key match (rejects unstamped `unknown` key) |
| Platform key SSOT | `harness_packaging/platform_key.py` → codegen `runtime/install_guard/platform.py` | Build + runtime platform key alignment |

## Build Pipeline

```bash
uv sync --group build
.venv/bin/python scripts/assemble_production.py
verify-harness-distribution
```

**Not PyArmor/obfuscation.** The modules declared in `core_manifest.yaml` are compiled with **Nuitka** to native `.so` / `.pyd`; the complete source is published in the GitHub repository (MIT).

## Consumer Install (PyPI)

`pyproject.toml` defines the `compiled-core` extra (platform markers). After a release wheel containing that extra is on PyPI, consumers install:

```bash
pip install 'myrm-agent-harness[file-parsers,web,...,compiled-core]==0.1.0'
```

In `myrm-agent-server`, `uv sync` resolves the harness from the in-repo path source (`[tool.uv.sources]`, editable), not from PyPI.

Editable dev: `pip install -e /path/to/myrm-agent-harness[...]` when harness source is checked out locally.

## Development Mode

Editable install ships all `.py` source. `runtime.install_guard.probe.get_distribution_mode()` returns `source`.

**In-repo dev**: the harness lives in this repository (`myrm-agent-harness/`) and `myrm-agent-server/pyproject.toml` declares `[tool.uv.sources] myrm-agent-harness = { path = "../myrm-agent-harness", editable = true }`, so the `uv sync` run by `scripts/dev/setup.sh` and `scripts/install.sh` installs it editable. `scripts/install.sh` verifies the install with `python -m myrm_agent_harness.runtime.install_guard.verify`; `scripts/dev/dev.ps1` refuses to start when the server venv imports a harness other than the in-repo source. See `scripts/_ARCH.md`.

## Docker (Server Runtime)

| File | Audience | Harness source |
|------|----------|----------------|
| `myrm-agent-server/docker/Dockerfile.official` | Cloud runtime image (non-root) | wheel built in-image (`uv build --wheel`) from `myrm-agent-harness/`, installed over the `uv.lock` environment |
| `myrm-agent-server/Dockerfile` | OSS public image | wheel built in-image (`uv build --wheel`) from `myrm-agent-harness/`, everything else from `uv.lock` |

```bash
# OSS public image (myrm-agent repo root context)
docker build -f myrm-agent-server/Dockerfile -t myrm-server .

# Official image (same context)
docker build -f myrm-agent-server/docker/Dockerfile.official -t myrm/runtime:local .
```

## PyPI Publish

Tag `harness-v*` (e.g. `harness-v0.1.0rc1`, aligned with `project.version`) on the **myrm-agent** repository triggers `.github/workflows/harness-publish.yml` (the repository-root workflow; GitHub only runs workflows kept at the repository root, never in a subproject's own `.github` directory): the `harness-v` prefix is what separates a harness release from the desktop release, which uses plain `v*`:

0. `scripts/verify_release_tag.py` asserts `refs/tags/harness-v{version}` matches `project.version` before any wheel build
1. Matrix build eight `myrm-agent-harness-core-*` wheels, each on a runner with its platform key's own CPU (Nuitka cannot cross-compile: `--target` is wasi-only and `--macos-target-arch` is capped by the running Python, so a foreign-CPU build silently yields the host's code)
2. Build stripped release wheel (`scripts/build_release_wheel.py`: strip manifest `.py` + inline artifact verify)
3. `validate-wheels` job runs `scripts/validate_pypi_wheels.py` on release + all core wheels (count/version + zip artifact scan)
4. `publish-release` job uploads the release wheel (OIDC, `environment: pypi`)
5. `publish-core` matrix (one job per platform) uploads each core wheel — OIDC tokens are project-scoped; batch upload fails with 403
6. `publish-verify` runs `scripts/verify_pypi_publish.py` (release + 6 bootstrapped core wheels mandatory; musl mandatory once indexed; see `bootstrap_pypi_core_upload.sh`)

Alpine/musl deployments: use the `compiled-core-musl` extra. PEP 508 cannot distinguish glibc vs musl on Linux; do not install both linux extras on the same host.

`[tool.uv] exclude-dependencies` (uv >= 0.9.8) in `pyproject.toml` lists the eight `myrm-agent-harness-core-*` packages, so `uv lock` / `uv sync` never resolve `compiled-core` or `compiled-core-musl`: their pins name versions that exist on PyPI only after the release is published. The published wheel metadata keeps the pins. A platform added to `harness_packaging/platforms.py` (`PUBLISH_PLATFORMS`) must be added to that list too, otherwise `uv lock` fails on the unsatisfiable pin.

CI build jobs use `uv sync --only-group build --frozen` and `uv run --no-project` so the editable project is not installed before wheels exist on PyPI. Because the project itself is not installed there, the `build` group must carry every third-party module the build scripts import at module scope (it lists `PyYAML` for the manifest loader for this reason). CI test jobs (`harness-test.yml`, `harness-performance.yml`) install the project with `uv sync --python 3.13 --locked --extra all` (`harness-test.yml` adds `--group dev` and runs `uv run --no-sync`). `--locked` fails on a stale lock, so run `UV_DEFAULT_INDEX=https://pypi.org/simple uv lock` and commit `uv.lock` after every `pyproject.toml` change, including the `project.version` bump of a release. The index is part of the command because uv records it, and every file URL it receives, in each lock entry: a plain `uv lock` behind a mirror rewrites every registry source and download URL in the lock to that mirror, and `tests/architecture/test_core_dependencies.py::test_uv_lock_resolves_from_pypi` rejects such a lock. The `build` group packages (`nuitka`, `build`, ...) that compile and package the release are whatever `uv.lock` pins: re-locking keeps them, `uv lock --upgrade` moves them, so review those entries in the lock diff or restore them with `--upgrade-package <name>==<version>`.

Each PyPI project needs a GitHub publisher: Owner `lyleway`, repository `myrm-agent`, workflow `harness-publish.yml`, environment `pypi`.

One-time bootstrap for new core project names (OIDC cannot create projects): `scripts/bootstrap_pypi_core_upload.sh` with `PYPI_API_TOKEN`, then add Trusted Publisher on PyPI. After musl projects exist, `verify_pypi_publish.py` automatically requires musl wheels for that version.

## CI

| Workflow | Role |
|----------|------|
| `harness-publish.yml` | `harness-v*` tag release → PyPI (OIDC upload for release + 8 core wheels; verify 6 + indexed musl); matrix from `.github/core-platform-matrix.json` at the repository root, every runner on its key's CPU (`test_core_platform_matrix.py`); gates upload on `harness-test.yml`, `harness-cli-contract.yml`, and `harness-performance.yml` via `workflow_call` |
| `harness-boundary.yml` | Fast push/PR architecture gates (`boundary_check`, fractal docs, `_ARCH` inventory, import resolvability, package layout, `-m "architecture and not slow"`) |
| `harness-test.yml` | Full cross-platform suite (`unit`, real OS/browser/pty, `fresh-install`, and `distribution-packaging-slow` dual-wheel packaging checks) on PRs, `workflow_dispatch`, and tag releases via `workflow_call`; locked source tree (`uv sync --locked`: `[all]` + `dev` group; `compiled-core*` excluded via `[tool.uv]`) |
| `harness-cli-contract.yml` | Pull requests that touch `toolkits/acp` or `toolkits/terminal`, on demand (`workflow_dispatch`), and before every harness release (`harness-publish.yml` calls it, and no wheel is uploaded while it is red): the latest real `claude` / `codex` / `gemini` / `qwen` / `kimi` / `opencode` / `pi` against the flags, tier values and ACP handshake capabilities the delegation runtime relies on, plus resume flags and failure classification (no login, no model); real turns run only where `CONTRACT_*_API_KEY` secrets exist and the run says so when they do not |

## References

- [FRAMEWORK_DESIGN_PRINCIPLES.md §5](../FRAMEWORK_DESIGN_PRINCIPLES.md)
