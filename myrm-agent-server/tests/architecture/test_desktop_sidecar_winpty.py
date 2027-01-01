"""The Windows build carries pywinpty's native files, and a bundle that lacks one fails the build.

The terminal of a Windows install runs on pywinpty. Its pseudo console is a console host and DLLs that sit beside the
module and are loaded by path, where PyInstaller's scan of `import` statements does not look: a bundle without them
builds, starts and passes /health, and every terminal then ends the moment it opens. `bundle_inventory.winpty_options`
asks for the files on Windows, and `bundle_verify.winpty_problems` reads the finished bundle back against the files of
the pywinpty the build installed.
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import cast

import pytest

from tests.support.desktop_release import sidecar_build_module, sidecar_module

# The conftest leaves test_desktop_* to desktop-contracts.yml; this mark also puts the file in the architecture gate.
pytestmark = pytest.mark.architecture

# What pywinpty 3.x installs beside its Python, as relative names inside its package directory.
_NATIVE = ("OpenConsole.exe", "_winpty.cp313-win_amd64.pyd", "conpty.dll", "winpty-agent.exe", "winpty.dll")


@pytest.fixture(scope="module")
def build() -> ModuleType:
    return sidecar_build_module()


@pytest.fixture(scope="module")
def inventory() -> ModuleType:
    return sidecar_module("bundle_inventory")


@pytest.fixture(scope="module")
def verify() -> ModuleType:
    return sidecar_module("bundle_verify")


def _installed_winpty(root: Path) -> Path:
    """A pywinpty package directory: its Python, its tests and its native files."""
    package = root / "site-packages" / "winpty"
    (package / "tests").mkdir(parents=True)
    for name in ("__init__.py", "ptyprocess.py", "_winpty.pyi", "tests/test_pty.py", *_NATIVE):
        (package / name).write_text("", encoding="utf-8")
    return package


def _bundle(root: Path, *, without: tuple[str, ...] = ()) -> Path:
    """The bundle's `_internal` directory, holding every native file of pywinpty except `without`."""
    internal = root / "bundle" / "_internal"
    (internal / "winpty").mkdir(parents=True)
    for name in _NATIVE:
        if name not in without:
            (internal / "winpty" / name).write_text("", encoding="utf-8")
    return internal


def test_only_a_windows_build_asks_for_pywinpty(inventory: ModuleType) -> None:
    on_windows = inventory.winpty_options("win32")

    assert on_windows == [
        "--hidden-import", "winpty", "--collect-binaries", "winpty", "--collect-data", "winpty",
    ]  # fmt: skip
    assert inventory.winpty_options("darwin") == inventory.winpty_options("linux") == []


def test_the_options_leave_out_the_package_s_tests_and_with_them_pytest(inventory: ModuleType) -> None:
    assert "--collect-all" not in inventory.winpty_options("win32")


def test_the_build_asks_for_the_platform_it_runs_on_unless_told_otherwise(inventory: ModuleType) -> None:
    assert inspect.signature(inventory.winpty_options).parameters["platform"].default == sys.platform


def test_the_pyinstaller_command_carries_the_options(build: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build, "winpty_options", lambda: ["--winpty-sentinel"])

    command = build.pyinstaller_command(Path("python"), tmp_path)

    assert command.count("--winpty-sentinel") == 1


def test_the_native_files_are_read_off_the_installed_package(inventory: ModuleType, tmp_path: Path) -> None:
    files = inventory.winpty_native_files(_installed_winpty(tmp_path))

    assert files == sorted(PurePosixPath(name) for name in _NATIVE)


def test_a_directory_with_no_native_file_is_not_pywinpty_and_fails_instead_of_checking_nothing(
    inventory: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "winpty").mkdir()
    (tmp_path / "winpty" / "__init__.py").write_text("", encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="holds no native file"):
        inventory.winpty_native_files(tmp_path / "winpty")


def _verified(
    verify: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, internal: Path, bundled: set[str], platform: str
) -> list[str]:
    monkeypatch.setattr(verify, "installed_package_dir", lambda _python, _package: _installed_winpty(tmp_path / "build"))
    return cast("list[str]", verify.winpty_problems(internal, bundled, platform))


def test_a_complete_windows_bundle_has_no_problem(verify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _verified(verify, monkeypatch, tmp_path, _bundle(tmp_path), {"winpty"}, "win32") == []


@pytest.mark.parametrize("lost", _NATIVE)
def test_the_verifier_names_each_native_file_a_windows_bundle_lost(
    verify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    problems = _verified(verify, monkeypatch, tmp_path, _bundle(tmp_path, without=(lost,)), {"winpty"}, "win32")

    assert len(problems) == 1
    assert f"1 of {len(_NATIVE)} pywinpty native files are not in the bundle" in problems[0]
    assert lost in problems[0]
    assert all(name not in problems[0] for name in _NATIVE if name != lost)


def test_the_verifier_names_a_windows_bundle_that_lost_the_module(
    verify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    problems = _verified(verify, monkeypatch, tmp_path, _bundle(tmp_path), set(), "win32")

    assert problems == ["the pywinpty module is not in the bundle"]


def test_a_build_environment_without_pywinpty_fails_the_check_instead_of_passing_it(
    verify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def not_installed(_python: Path, package: str) -> Path:
        raise FileNotFoundError(f"{package} is not installed")

    monkeypatch.setattr(verify, "installed_package_dir", not_installed)

    problems = verify.winpty_problems(_bundle(tmp_path), {"winpty"}, "win32")

    assert len(problems) == 1
    assert "pywinpty cannot be checked" in problems[0] and "winpty is not installed" in problems[0]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_bundle_of_another_platform_is_not_held_to_pywinpty(
    verify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    nothing = tmp_path / "bundle" / "_internal"
    nothing.mkdir(parents=True)

    assert _verified(verify, monkeypatch, tmp_path, nothing, set(), platform) == []


def test_the_bundle_check_runs_the_pywinpty_check_for_the_platform_it_is_given(
    verify: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(verify, "bundled_module_names", lambda _executable: set(verify.LAZY_THIRD_PARTY_PACKAGES))
    monkeypatch.setattr(verify, "first_party_modules", lambda *_args: {})
    monkeypatch.setattr(verify, "domain_manifests", lambda _harness: [])
    monkeypatch.setattr(verify, "harness_data_files", lambda _harness: [])
    monkeypatch.setattr(verify, "monty_problems", lambda _internal, _bundled: [])
    monkeypatch.setattr(verify, "winpty_problems", lambda _internal, _bundled, platform: [f"checked on {platform}"])

    problems = verify.bundle_problems(tmp_path / "bundle" / "backend", Path("app"), Path("harness"), platform="win32")

    assert problems == ["checked on win32"]
