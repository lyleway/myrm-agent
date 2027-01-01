"""First-party Python that the sidecar bundle must contain, read off the source trees instead of the import scan.

PyInstaller bundles the modules that its scan of `import` statements reaches. The server also loads parts of itself
under a name it computes at run time (the channel registry calls `importlib.import_module` on a table of provider
modules) and nothing in the scan connects such a string to a file: a provider that no code imports is left out of the
bundle, the build succeeds, the backend starts, and the channel answers "unavailable" in the packaged app only.

So the build does not trust the scan for first-party code. Every `.py` file of the server's `app/` and of the harness
package becomes a hidden import, whatever imports it and whether or not its directory has an `__init__.py`. One
generated hook per top-level package carries the list, which keeps the PyInstaller command line short.

The built-in domain tools are ordinary modules: `domain_skills/builtin/__init__.py` imports each one by name, so a
skill directory must be an identifier (`x_com`, not `x-com`). The skill manifests are JSON that the domain skill store
reads by path; `--collect-data` ships them, and `domain_manifests` lists them for bundle_verify.py.

The data files the harness reads by `__file__` are shipped by `--collect-data`; the build does not take that on trust
either, and bundle_verify.py looks for the files this module lists.

The HTTP-server import path now loads third-party stacks lazily: the MCP SDK, LangChain/LangGraph, the HTML and image
pipeline, and the QR/encoding helpers are imported only by the feature that needs them. PyInstaller's scan of the
server's hidden imports still reaches them through bytecode, but a future module loaded under a computed name would
leave one out without breaking the build. `LAZY_THIRD_PARTY_PACKAGES` names the packages measured out of
`import app.main` for the bundle to carry and bundle_verify.py to require.

The scripts of `browser_execute_script_tool` run in a worker executable of the Monty interpreter. The
`pydantic-monty-runtime` wheel installs it into the environment's scripts directory, where no import scan looks, and the
compiled client imports one of its own modules by name from start-up code that the scan cannot read. The bundle takes
both explicitly, because one that lacks either builds and starts and then answers every script that the runtime is
unavailable.

The terminal of a Windows install runs on pywinpty, and its pseudo console is not Python: the compiled core, the console
host and the DLLs sit beside the module and are loaded by path, where no import scan looks. Only Windows installs the
package (the harness `terminal` extra), so only a Windows build asks for it, and a bundle that lacks the files still
builds and starts and then ends every terminal as soon as it opens.

[INPUT]
- The server's `app/` and the harness package source trees (POS: the first-party code the bundle must contain)
- The build's Python interpreter (POS: asked where an installed package lives, without importing it)

[OUTPUT]
- first_party_modules, write_inventory_hooks: every first-party module as a hidden import, one generated hook per
  top-level package
- domain_manifests: the built-in domain skill manifests, which the domain skill store reads as data
- harness_data_files, HARNESS_DATA_DIRS: the data files the harness reads by `__file__`
- CHANNEL_SDKS_NOT_SHIPPED, exclude_options: the channel SDKs the bundle leaves out
- LAZY_THIRD_PARTY_PACKAGES: third-party import roots first-party code loads lazily that the bundle must still carry
- installed_monty_worker, monty_options, monty_worker_name, MONTY_WORKER_DIR, MONTY_REQUIRED_MODULES: the Monty worker
  and client the bundle must carry
- WINPTY_PACKAGE, winpty_options, winpty_native_files: pywinpty and the native files of it that a Windows bundle carries
- installed_package_dir: the directory the build's Python imports a package from
- HARNESS_PACKAGE, HOOKS_DIR: the harness package's import name and the directory name of the generated hooks

[POS]
Single source of truth for what the sidecar bundle must contain and which channel SDKs stay out: build.py turns it
into PyInstaller options and bundle_verify.py checks the finished bundle against it.
"""

from __future__ import annotations

import keyword
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import NamedTuple

SERVER_PACKAGE = "app"
HARNESS_PACKAGE = "myrm_agent_harness"
# Name of the directory, under the build's work directory, that holds the generated hooks.
HOOKS_DIR = "hooks"

# Where the harness keeps its built-in domain skills, relative to the harness package.
DOMAIN_SKILLS_DIR = PurePosixPath("toolkits/browser/domain_skills/builtin")

# Data the harness reads by ``__file__`` and cannot serve a model call without, relative to the harness package: the
# model catalog (context windows, prices and capabilities) and the token-count tables. A bundle that lacks one still
# builds and starts, and the catalog then answers with nothing and token counts reach for the network.
HARNESS_DATA_DIRS = (PurePosixPath("toolkits/llms/catalog/data"), PurePosixPath("utils/_tiktoken_tables"))

# The Monty client package and the module of it that the compiled core imports by name while it starts, which
# PyInstaller's scan of `import` statements cannot reach; bundle_verify.py requires both in the bundle.
MONTY_PACKAGE = "pydantic_monty"
MONTY_REQUIRED_MODULES = (MONTY_PACKAGE, f"{MONTY_PACKAGE}._binary")

# Folder of the bundle's data directory that holds the worker; monty_runtime_hook.py names the same folder at run time.
MONTY_WORKER_DIR = "monty_runtime"

# pywinpty, the pseudo console of the Windows terminal, and the kinds of file it ships beside its Python.
WINPTY_PACKAGE = "winpty"
_WINPTY_NATIVE_SUFFIXES = frozenset({".pyd", ".dll", ".exe"})

# Directories that hold no first-party code: caches, and what a developer's `npm install` leaves in the WhatsApp bridge.
_PRUNED_DIRS = frozenset({"__pycache__", "node_modules"})


class LeftOut(NamedTuple):
    """A third-party package the bundle leaves out although first-party code imports it."""

    channel: str  # the channel type that needs the package; the settings page reports it as unavailable
    reason: str


# Channel SDKs left out of the desktop bundle: the providers that use them load the SDK at start-up, which lengthens
# every launch and enlarges the bundle, and whether the desktop app offers these channels is an open product decision.
# With every provider in the inventory PyInstaller scans their `import discord` / `import mautrix` statements and would
# pull the SDKs in; `--exclude-module` keeps them out, and bundle_verify.py proves they are out. The architecture test
# test_desktop_sidecar_modules.py ties each entry to a channel that the registry reports when its SDK is missing.
CHANNEL_SDKS_NOT_SHIPPED = {
    "discord": LeftOut("discord", "discord.py (extra channels-sdk), imported at module level by the Discord provider"),
    "davey": LeftOut("discord", "end-to-end encryption of Discord voice, installed with discord.py[voice]"),
    "mautrix": LeftOut("matrix", "the Matrix client library (extra matrix)"),
    "aiohttp_socks": LeftOut("matrix", "SOCKS proxy support of the Matrix client (extra matrix)"),
}

# Third-party import roots that first-party code imports lazily: each one was loaded by `import app.main` before the
# cold-start change (6,883 -> 4,584 modules) and is now imported only by the feature that needs it. PyInstaller must
# still bundle them all; bundle_verify.py checks the finished PYZ and tests/architecture/test_desktop_sidecar_modules.py
# pins each name to a real import in app/ or the harness package.
LAZY_THIRD_PARTY_PACKAGES = (
    "PIL",
    "aiohttp",
    "bs4",
    "certifi",
    "charset_normalizer",
    "httpx2",
    "langchain",
    "langchain_core",
    "langgraph",
    "lxml",
    "markdown_it",
    "mcp",
    "packaging",
    "qrcode",
    "tenacity",
    "urllib3",
    "uvicorn",
)


def installed_package_dir(python: Path, package: str) -> Path:
    """The directory `python` imports `package` from, found without importing the package."""
    probe = (
        "import importlib.util, sys\n"
        "spec = importlib.util.find_spec(sys.argv[1])\n"
        "print(spec.submodule_search_locations[0] if spec and spec.submodule_search_locations else '')"
    )
    # UTF-8 on both ends: the child encodes its output with the locale's code page otherwise, and a path in a user
    # name the code page cannot hold would not survive the pipe.
    found = subprocess.run(
        [str(python), "-X", "utf8", "-c", probe, package], check=True, capture_output=True, encoding="utf-8"
    ).stdout.strip()
    if not found:
        raise FileNotFoundError(f"{package} is not installed for {python}")
    return Path(found)


def monty_worker_name() -> str:
    return "monty.exe" if os.name == "nt" else "monty"


def installed_monty_worker(python: Path) -> Path:
    """The worker `python` has installed, found where the `pydantic-monty-runtime` wheel puts it: its scripts directory.

    A worker found on PATH or named by MONTY_BIN would make the bundle depend on the machine that built it.
    """
    probe = "import sysconfig; print(sysconfig.get_path('scripts'))"
    scripts = subprocess.run(
        [str(python), "-X", "utf8", "-c", probe], check=True, capture_output=True, encoding="utf-8"
    ).stdout.strip()
    worker = Path(scripts) / monty_worker_name()
    if not worker.is_file():
        raise FileNotFoundError(
            f"The Monty worker is not installed for {python} ({worker} is missing): the harness `browser` extra "
            "installs it with pydantic-monty-runtime, so sync the environment from uv.lock with all extras"
        )
    return worker


def monty_options(worker: Path, data_sep: str) -> list[str]:
    """`--add-binary` for the worker, into MONTY_WORKER_DIR, and every submodule of the client."""
    return ["--add-binary", f"{worker}{data_sep}{MONTY_WORKER_DIR}", "--collect-submodules", MONTY_PACKAGE]


def winpty_options(platform: str = sys.platform) -> list[str]:
    """The options that carry pywinpty and its native files on Windows, the only platform that installs it.

    Its binaries and data files are taken one by one rather than with `--collect-all`, which would also pull in the
    package's own tests and, through them, pytest.
    """
    if platform != "win32":
        return []
    return ["--hidden-import", WINPTY_PACKAGE, "--collect-binaries", WINPTY_PACKAGE, "--collect-data", WINPTY_PACKAGE]


def winpty_native_files(package_dir: Path) -> list[PurePosixPath]:
    """The compiled core, console host and DLLs of the pywinpty installed at `package_dir`, relative to it.

    Read off the installed package, so a release that renames or adds one is carried and checked without an edit here.
    """
    files = sorted(
        PurePosixPath(path.relative_to(package_dir).as_posix())
        for path in package_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in _WINPTY_NATIVE_SUFFIXES
    )
    if not files:
        raise FileNotFoundError(f"{package_dir} holds no native file: it is not the pywinpty package the build installed")
    return files


def domain_manifests(harness_dir: Path) -> list[Path]:
    """The built-in domain skill manifests, which the domain skill store reads as data."""
    return sorted((harness_dir / DOMAIN_SKILLS_DIR).glob("*/manifest.json"))


def harness_data_files(harness_dir: Path) -> list[Path]:
    """Every data file under HARNESS_DATA_DIRS; a directory that holds none is an error, since nothing would ship it."""
    files: list[Path] = []
    for directory in HARNESS_DATA_DIRS:
        found = sorted(
            path
            for path in (harness_dir / directory).rglob("*")
            if path.is_file() and path.suffix != ".py" and not _PRUNED_DIRS.intersection(path.parts)
        )
        if not found:
            raise FileNotFoundError(f"{directory} holds no data file under {harness_dir}: update HARNESS_DATA_DIRS")
        files += found
    return files


def package_modules(package_dir: Path, package: str) -> list[str]:
    """Dotted names of every module under `package_dir`, the directory of the top-level package `package`.

    A `.py` file that cannot be imported by name is an error: it would be neither bundled nor noticed.
    """
    modules: list[str] = []
    for directory, subdirs, names in os.walk(package_dir):
        subdirs[:] = sorted(name for name in subdirs if name not in _PRUNED_DIRS)
        for name in sorted(names):
            path = Path(directory) / name
            if path.suffix != ".py":
                continue
            parts = [package, *path.relative_to(package_dir).with_suffix("").parts]
            if parts[-1] == "__init__":
                parts.pop()
            if not all(part.isidentifier() and not keyword.iskeyword(part) for part in parts):
                raise ValueError(f"{path} cannot be imported by name: rename it to an identifier")
            modules.append(".".join(parts))
    return modules


def first_party_modules(app_dir: Path, harness_dir: Path) -> dict[str, list[str]]:
    """The modules the bundle must contain, per top-level package."""
    return {
        SERVER_PACKAGE: package_modules(app_dir, SERVER_PACKAGE),
        HARNESS_PACKAGE: package_modules(harness_dir, HARNESS_PACKAGE),
    }


def write_inventory_hooks(hooks_dir: Path, app_dir: Path, harness_dir: Path) -> None:
    """Write `hook-<package>.py` for each top-level package: PyInstaller runs it when the package is in the build."""
    hooks_dir.mkdir(parents=True, exist_ok=True)
    header = "# Generated by sidecar/bundle_inventory.py: every module of the package, however it is loaded.\n"
    for package, modules in first_party_modules(app_dir, harness_dir).items():
        listing = "".join(f"    {name!r},\n" for name in modules)
        (hooks_dir / f"hook-{package}.py").write_text(f"{header}hiddenimports = [\n{listing}]\n", encoding="utf-8")


def exclude_options() -> list[str]:
    """`--exclude-module` options for CHANNEL_SDKS_NOT_SHIPPED."""
    return [option for package in CHANNEL_SDKS_NOT_SHIPPED for option in ("--exclude-module", package)]
