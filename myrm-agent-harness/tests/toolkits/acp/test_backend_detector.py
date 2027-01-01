"""Tests for BackendDetector — CLI backend auto-detection."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector, DetectedBackend
from myrm_agent_harness.toolkits.acp.drivers import known_backends

pytestmark = pytest.mark.filterwarnings("ignore::RuntimeWarning:unittest.mock")

_NEEDS_A_SHELL = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in CLI is a shell script")


@pytest.fixture(autouse=True)
def _reset_backend_detector_cache() -> Iterator[None]:
    default_ttl = BackendDetector._cache_ttl_seconds
    BackendDetector._cache_ttl_seconds = 300.0
    BackendDetector.invalidate_shared_cache()
    yield
    BackendDetector.invalidate_shared_cache()
    BackendDetector._cache_ttl_seconds = default_ttl


class TestDetectedBackend:
    def test_frozen_dataclass(self) -> None:
        db = DetectedBackend(name="claude", path="/usr/bin/claude", version="1.0.0")
        assert db.name == "claude"
        assert db.path == "/usr/bin/claude"
        assert db.version == "1.0.0"

    def test_version_optional(self) -> None:
        db = DetectedBackend(name="codex", path="/usr/bin/codex")
        assert db.version is None


class TestBackendDetectorDetect:
    @pytest.mark.asyncio
    async def test_detects_every_agent_of_the_contract_in_its_order(self) -> None:
        detector = BackendDetector()
        with patch.object(detector, "_find_executable", side_effect=lambda name: f"/usr/bin/{name}"):
            results = await detector.detect(include_version=False)

        assert [backend.name for backend in results] == list(known_backends())
        assert list(known_backends()) == ["claude", "codex", "gemini", "qwen", "kimi", "opencode", "pi"]

    @pytest.mark.asyncio
    async def test_detect_finds_nothing_when_no_backends(self) -> None:
        detector = BackendDetector()
        with patch.object(detector, "_find_executable", return_value=None):
            results = await detector.detect()
        assert results == []

    @pytest.mark.asyncio
    async def test_detect_finds_claude(self) -> None:
        detector = BackendDetector()

        def fake_find(name: str) -> str | None:
            return "/usr/local/bin/claude" if name == "claude" else None

        with (
            patch.object(detector, "_find_executable", side_effect=fake_find),
            patch.object(detector, "_get_version", return_value="1.2.3"),
        ):
            results = await detector.detect(include_version=True)

        assert len(results) == 1
        assert results[0].name == "claude"
        assert results[0].path == "/usr/local/bin/claude"
        assert results[0].version == "1.2.3"

    @pytest.mark.asyncio
    async def test_detect_without_version(self) -> None:
        detector = BackendDetector()

        with (
            patch.object(detector, "_find_executable", return_value="/bin/claude"),
            patch.object(detector, "_get_version") as mock_ver,
        ):
            results = await detector.detect(include_version=False)

        mock_ver.assert_not_called()
        assert all(r.version is None for r in results)

    @pytest.mark.asyncio
    async def test_detect_caches_results(self) -> None:
        detector = BackendDetector()
        with patch.object(detector, "_find_executable", return_value=None):
            first = await detector.detect()
            second = await detector.detect()
        assert first is second

    @pytest.mark.asyncio
    async def test_detect_cache_shared_across_instances(self) -> None:
        d1 = BackendDetector()
        d2 = BackendDetector()
        with patch.object(BackendDetector, "_find_executable", return_value=None) as mock_find:
            first = await d1.detect(include_version=False)
            second = await d2.detect(include_version=False)
        assert first is second
        assert mock_find.call_count > 0

    @pytest.mark.asyncio
    async def test_invalidate_cache_forces_redetect(self) -> None:
        detector1 = BackendDetector()
        detector2 = BackendDetector()
        call_count = 0

        def counting_find(name: str) -> str | None:
            nonlocal call_count
            call_count += 1
            return None

        with patch.object(BackendDetector, "_find_executable", side_effect=counting_find):
            await detector1.detect()
            first_count = call_count
            detector2.invalidate_cache()
            await detector1.detect()
            assert call_count > first_count

    @pytest.mark.asyncio
    async def test_detect_refresh_forces_redetect(self) -> None:
        detector = BackendDetector()
        call_count = 0

        def counting_find(name: str) -> str | None:
            nonlocal call_count
            call_count += 1
            return None

        with patch.object(BackendDetector, "_find_executable", side_effect=counting_find):
            first = await detector.detect(include_version=False)
            first_count = call_count
            second = await detector.detect(include_version=False, refresh=True)

        assert call_count > first_count
        assert first is not second

    @pytest.mark.asyncio
    async def test_detect_cache_stale_ttl_forces_redetect(self) -> None:
        detector = BackendDetector()
        BackendDetector._cache_ttl_seconds = -1.0
        call_count = 0

        def counting_find(name: str) -> str | None:
            nonlocal call_count
            call_count += 1
            return None

        with patch.object(BackendDetector, "_find_executable", side_effect=counting_find):
            first = await detector.detect(include_version=False)
            first_count = call_count
            second = await detector.detect(include_version=False)

        assert call_count > first_count
        assert first is not second


class TestGetVersion:
    """``_get_version`` runs the real executable, so the cases are real scripts."""

    @staticmethod
    def _cli(directory: Path, body: str) -> str:
        path = directory / "claude"
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        return str(path)

    @_NEEDS_A_SHELL
    @pytest.mark.asyncio
    async def test_extracts_version_string(self, tmp_path: Path) -> None:
        cli = self._cli(tmp_path, 'echo "claude 1.5.0"\necho "second line"\n')
        assert await BackendDetector()._get_version(cli) == "claude 1.5.0"

    @_NEEDS_A_SHELL
    @pytest.mark.asyncio
    async def test_a_failing_command_has_no_version(self, tmp_path: Path) -> None:
        cli = self._cli(tmp_path, 'echo "Error: broken install"\nexit 1\n')
        assert await BackendDetector()._get_version(cli) is None

    @_NEEDS_A_SHELL
    @pytest.mark.asyncio
    async def test_a_silent_command_has_no_version(self, tmp_path: Path) -> None:
        assert await BackendDetector()._get_version(self._cli(tmp_path, "exit 0\n")) is None

    @pytest.mark.asyncio
    async def test_returns_none_on_os_error(self) -> None:
        assert await BackendDetector()._get_version("/bad/path") is None

    @_NEEDS_A_SHELL
    @pytest.mark.asyncio
    async def test_versions_of_several_backends_are_asked_at_once(self, tmp_path: Path) -> None:
        # A probe answers only after all three have started, so an answer can come
        # only from probes that really ran side by side, however loaded the machine is.
        started = tmp_path / "started"
        started.mkdir()
        body = (
            f'touch "{started}/$$"\n'
            "for _ in $(seq 1 100); do\n"
            f'  [ "$(ls "{started}" | wc -l)" -ge 3 ] && echo v && exit 0\n'
            "  sleep 0.05\n"
            "done\n"
            "exit 1\n"
        )
        probes = [self._cli(tmp_path, body)]
        for index in range(2):
            directory = tmp_path / f"d{index}"
            directory.mkdir()
            probes.append(self._cli(directory, body))

        assert await BackendDetector()._versions(probes) == ["v", "v", "v"]


class TestCacheCrossConversion:
    """The versioned and the plain answer are cached apart, yet one search serves both readers: a plain answer is
    given its versions, a versioned one is stripped of them, and the executables are never searched twice."""

    @staticmethod
    def _names_and_versions(backends: list[DetectedBackend]) -> list[tuple[str, str | None]]:
        return [(backend.name, backend.version) for backend in backends]

    @pytest.mark.asyncio
    async def test_a_versioned_detection_leaves_the_plain_answer_behind(self) -> None:
        detector = BackendDetector()
        with (
            patch.object(detector, "_find_executable", return_value="/usr/bin/claude") as find,
            patch.object(detector, "_get_version", new_callable=AsyncMock, return_value="1.2.3") as probe,
        ):
            versioned = await detector.detect(include_version=True)
            searched, probed = find.call_count, probe.await_count
            plain = await detector.detect(include_version=False)

        assert self._names_and_versions(versioned) == [(name, "1.2.3") for name in known_backends()]
        assert self._names_and_versions(plain) == [(name, None) for name in known_backends()]
        assert (find.call_count, probe.await_count) == (searched, probed)

    @pytest.mark.asyncio
    async def test_a_plain_detection_is_given_its_versions_without_searching_again(self) -> None:
        detector = BackendDetector()
        with (
            patch.object(detector, "_find_executable", return_value="/usr/bin/claude") as find,
            patch.object(detector, "_get_version", new_callable=AsyncMock, return_value="4.5.6") as probe,
        ):
            plain = await detector.detect(include_version=False)
            searched = find.call_count
            versioned = await detector.detect(include_version=True)

        assert self._names_and_versions(plain) == [(name, None) for name in known_backends()]
        assert self._names_and_versions(versioned) == [(name, "4.5.6") for name in known_backends()]
        assert find.call_count == searched
        assert probe.await_count == len(versioned)

    @pytest.mark.asyncio
    async def test_a_plain_answer_that_ran_out_is_made_again_from_the_versioned_one(self) -> None:
        detector = BackendDetector()
        with (
            patch.object(detector, "_find_executable", return_value="/usr/bin/claude") as find,
            patch.object(detector, "_get_version", new_callable=AsyncMock, return_value="1.2.3") as probe,
        ):
            await detector.detect(include_version=False)
            await detector.detect(include_version=True)
            # Giving the plain answer its versions dates only the versioned answer anew, so the plain one runs out first.
            plain_dated = BackendDetector._cache_without_version_at
            assert plain_dated is not None
            BackendDetector._cache_without_version_at = plain_dated - BackendDetector._cache_ttl_seconds - 1
            searched, probed = find.call_count, probe.await_count

            plain = await detector.detect(include_version=False)
            again = await detector.detect(include_version=False)

        assert self._names_and_versions(plain) == [(name, None) for name in known_backends()]
        assert (find.call_count, probe.await_count) == (searched, probed)
        assert again is plain


@_NEEDS_A_SHELL
class TestDetectWithAuth:
    @staticmethod
    def _cli(directory: Path, name: str, body: str) -> str:
        path = directory / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        return str(path)

    @pytest.mark.asyncio
    async def test_detect_with_auth_combines_state(self, tmp_path: Path) -> None:
        detector = BackendDetector()
        found = [DetectedBackend(name="codex", path=self._cli(tmp_path, "codex", "exit 1\n"))]
        with patch.object(detector, "detect", AsyncMock(return_value=found)):
            pairs = await detector.detect_with_auth(env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})
        assert len(pairs) == 1
        backend, state = pairs[0]
        assert backend.name == "codex"
        assert state.status.value == "not_authenticated"

    @pytest.mark.asyncio
    async def test_the_cli_is_asked_who_is_logged_in(self, tmp_path: Path) -> None:
        detector = BackendDetector()
        claude = self._cli(tmp_path, "claude", 'echo \'{"loggedIn": true, "authMethod": "claude.ai"}\'\n')
        found = [DetectedBackend(name="claude", path=claude)]
        with patch.object(detector, "detect", AsyncMock(return_value=found)):
            [(_, state)] = await detector.detect_with_auth(env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})

        assert state.authenticated
        assert state.detail == "claude.ai"

    @pytest.mark.asyncio
    async def test_detect_with_auth_pass_through_kwargs(self, tmp_path: Path) -> None:
        detector = BackendDetector()
        mock_detect = AsyncMock(
            return_value=[DetectedBackend(name="codex", path=self._cli(tmp_path, "codex", "exit 1\n"))]
        )
        with patch.object(detector, "detect", mock_detect):
            await detector.detect_with_auth(
                env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
                include_version=True,
                refresh=True,
            )
        mock_detect.assert_awaited_once_with(include_version=True, refresh=True)
