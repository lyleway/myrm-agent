"""Where ``BackendDetector`` looks for a CLI: ``PATH``, the common install directories and npm's bin directory, and
what it does with a directory the user may not read."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector, _is_executable
from tests.support.refused_lookups import refuse_lookups

_COMMON_PATHS = "myrm_agent_harness.toolkits.acp.core.backend_detector._common_paths"


def _installed(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(0o755)
    return path


class TestFindExecutable:
    def test_finds_via_which(self) -> None:
        detector = BackendDetector()
        with patch("shutil.which", return_value="/usr/bin/claude"):
            result = detector._find_executable("claude")
        assert result == "/usr/bin/claude"

    def test_falls_back_to_common_paths(self, tmp_path: Path) -> None:
        """Test fallback to common paths when shutil.which returns None.

        Uses subprocess isolation to avoid cross-test shutil.which state leakage
        that occurs when claude CLI is installed on the system.
        """
        import subprocess

        fake_bin = tmp_path / "claude"
        fake_bin.touch()
        fake_bin.chmod(0o755)

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                f"""
import shutil
shutil.which = lambda *a, **kw: None

from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector
import myrm_agent_harness.toolkits.acp.core.backend_detector as _mod
from pathlib import Path

_mod._common_paths = lambda: (Path({str(tmp_path)!r}),)
detector = BackendDetector()
result = detector._find_executable("claude")
print(result or "NONE")
""",
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"Subprocess failed: {result.stderr}"
        assert result.stdout.strip() == str(fake_bin)

    def test_falls_back_to_npm_global(self) -> None:
        detector = BackendDetector()
        with (
            patch(
                "shutil.which",
                side_effect=lambda n: "/usr/bin/npm" if n == "npm" else None,
            ),
            patch(
                "myrm_agent_harness.toolkits.acp.core.backend_detector._common_paths",
                return_value=(),
            ),
            patch.object(detector, "_find_npm_global", return_value="/usr/lib/node/claude"),
        ):
            result = detector._find_executable("claude")
        assert result == "/usr/lib/node/claude"

    def test_returns_none_when_not_found(self) -> None:
        detector = BackendDetector()
        with (
            patch("shutil.which", return_value=None),
            patch(
                "myrm_agent_harness.toolkits.acp.core.backend_detector._common_paths",
                return_value=(),
            ),
            patch.object(detector, "_find_npm_global", return_value=None),
        ):
            assert detector._find_executable("nonexistent") is None

    def test_skips_a_common_path_the_user_may_not_read(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        refused = _installed(tmp_path / "refused" / "claude")
        readable = _installed(tmp_path / "readable" / "claude")
        refuse_lookups(monkeypatch, refused.parent)

        with (
            patch("shutil.which", return_value=None),
            patch(_COMMON_PATHS, return_value=(refused.parent, readable.parent)),
        ):
            assert BackendDetector()._find_executable("claude") == str(readable)


class TestFindNpmGlobal:
    def test_returns_none_when_npm_not_installed(self) -> None:
        detector = BackendDetector()
        with patch("shutil.which", return_value=None):
            assert detector._find_npm_global("claude") is None

    def test_finds_in_npm_bin(self, tmp_path: Path) -> None:
        detector = BackendDetector()
        npm_bin = tmp_path / "bin"
        npm_bin.mkdir()
        fake_npm = npm_bin / "npm"
        fake_npm.touch()
        fake_npm.chmod(0o755)
        fake_claude = npm_bin / "claude"
        fake_claude.touch()
        fake_claude.chmod(0o755)

        with patch("shutil.which", return_value=str(fake_npm)):
            result = detector._find_npm_global("claude")
        assert result == str(fake_claude)

    def test_an_npm_bin_the_user_may_not_read_holds_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        npm = _installed(tmp_path / "bin" / "npm")
        refuse_lookups(monkeypatch, _installed(tmp_path / "bin" / "claude"))

        with patch("shutil.which", return_value=str(npm)):
            assert BackendDetector()._find_npm_global("claude") is None


class TestIsExecutable:
    def test_executable_file(self, tmp_path: Path) -> None:
        f = tmp_path / "script"
        f.touch()
        f.chmod(0o755)
        assert _is_executable(f) is True

    @pytest.mark.skipif(sys.platform == "win32", reason="the executable bit is a POSIX notion")
    def test_non_executable_file(self, tmp_path: Path) -> None:
        f = tmp_path / "data"
        f.touch()
        f.chmod(0o644)
        assert _is_executable(f) is False
