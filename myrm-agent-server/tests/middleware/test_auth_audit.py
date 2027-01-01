"""Unit tests for auth audit JSONL logger."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import IO
from unittest.mock import patch

import pytest
from myrm_agent_harness.utils.log_rotation import FileLogRotator, LogRotationConfig

from app.middleware.auth_audit import AuthEventType, log_auth_event


@pytest.fixture
def tmp_audit_file(tmp_path: Path) -> Path:
    return tmp_path / "auth_audit.jsonl"


@pytest.fixture(autouse=True)
def _patch_audit_file(tmp_audit_file: Path) -> Iterator[None]:
    with patch("app.middleware.auth_audit.AUDIT_LOG_FILE", tmp_audit_file):
        with patch("app.middleware.auth_audit._rotator", None):
            yield


class TestAuthEventType:
    def test_enum_values(self) -> None:
        assert AuthEventType.AUTH_SUCCESS.value == "auth_success"
        assert AuthEventType.AUTH_FAILURE.value == "auth_failure"
        assert AuthEventType.RATE_LIMIT_EXCEEDED.value == "rate_limit_exceeded"
        assert AuthEventType.SESSION_REVOKED.value == "session_revoked"

    def test_enum_count(self) -> None:
        assert len(AuthEventType) == 4


class TestLogAuthEvent:
    def test_basic_success_event(self, tmp_audit_file: Path) -> None:
        log_auth_event(AuthEventType.AUTH_SUCCESS, "10.0.0.1", auth_source="sandbox_api_key")

        lines = tmp_audit_file.read_text().strip().split("\n")
        assert len(lines) == 1
        event = json.loads(lines[0])
        assert event["type"] == "auth_success"
        assert event["ip"] == "10.0.0.1"
        assert event["source"] == "sandbox_api_key"
        assert "ts" in event

    def test_failure_event_with_metadata(self, tmp_audit_file: Path) -> None:
        log_auth_event(
            AuthEventType.AUTH_FAILURE,
            "192.168.1.100",
            metadata={"path": "/api/v1/chats"},
        )

        lines = tmp_audit_file.read_text().strip().split("\n")
        event = json.loads(lines[0])
        assert event["type"] == "auth_failure"
        assert event["ip"] == "192.168.1.100"
        assert event["meta"]["path"] == "/api/v1/chats"
        assert "source" not in event

    def test_multiple_events_appended(self, tmp_audit_file: Path) -> None:
        log_auth_event(AuthEventType.AUTH_SUCCESS, "1.1.1.1", auth_source="sandbox_api_key")
        log_auth_event(AuthEventType.AUTH_FAILURE, "2.2.2.2")
        log_auth_event(AuthEventType.AUTH_SUCCESS, "3.3.3.3", auth_source="sandbox_api_key")

        lines = tmp_audit_file.read_text().strip().split("\n")
        assert len(lines) == 3

    def test_creates_parent_directory(self, tmp_path: Path) -> None:
        nested = tmp_path / "deep" / "nested" / "audit.jsonl"
        with patch("app.middleware.auth_audit.AUDIT_LOG_FILE", nested):
            log_auth_event(AuthEventType.AUTH_SUCCESS, "1.1.1.1", auth_source="test")
        assert nested.exists()

    def test_no_source_when_none(self, tmp_audit_file: Path) -> None:
        log_auth_event(AuthEventType.AUTH_FAILURE, "1.1.1.1")

        event = json.loads(tmp_audit_file.read_text().strip())
        assert "source" not in event

    def test_no_meta_when_none(self, tmp_audit_file: Path) -> None:
        log_auth_event(AuthEventType.AUTH_SUCCESS, "1.1.1.1", auth_source="test")

        event = json.loads(tmp_audit_file.read_text().strip())
        assert "meta" not in event

    def test_timestamp_is_numeric(self, tmp_audit_file: Path) -> None:
        log_auth_event(AuthEventType.AUTH_SUCCESS, "1.1.1.1", auth_source="test")

        event = json.loads(tmp_audit_file.read_text().strip())
        assert isinstance(event["ts"], float)
        assert event["ts"] > 0

    def test_write_error_does_not_raise(self, tmp_audit_file: Path) -> None:
        """Write failure should be swallowed (logged, not raised)."""
        tmp_audit_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_audit_file.write_text("")
        original_open = tmp_audit_file.open

        def _failing_open(mode: str = "r", encoding: str | None = None) -> IO[str]:
            if "a" in mode:
                raise PermissionError("denied")
            return original_open(mode, encoding=encoding)

        with patch.object(type(tmp_audit_file), "open", side_effect=_failing_open):
            log_auth_event(AuthEventType.AUTH_FAILURE, "1.1.1.1")

    def test_uncreatable_directory_does_not_raise(self, caplog: pytest.LogCaptureFixture) -> None:
        """The audit trail is a side channel: a log directory that cannot be created never fails the caller."""
        with patch.object(Path, "mkdir", side_effect=PermissionError("read-only file system")):
            log_auth_event(AuthEventType.AUTH_FAILURE, "1.1.1.1")

        assert "Failed to write auth audit log" in caplog.text

    def test_rotation_setup_failure_does_not_raise(self, caplog: pytest.LogCaptureFixture) -> None:
        with patch("app.middleware.auth_audit._get_rotator", side_effect=RuntimeError("settings unavailable")):
            log_auth_event(AuthEventType.AUTH_FAILURE, "1.1.1.1")

        assert "Failed to write auth audit log" in caplog.text


class TestConcurrentWriters:
    def test_threads_appending_across_rotations_keep_every_event(self, tmp_audit_file: Path) -> None:
        """Every rotation runs under the lock of the file, so no event is lost to a rotation or an archive name clash."""
        writers, events_each = 8, 25

        def write(thread: int) -> None:
            for n in range(events_each):
                log_auth_event(AuthEventType.AUTH_FAILURE, "10.0.0.1", metadata={"thread": thread, "n": n})

        # A size limit of zero rotates before every append, the densest rotation the audit file can see.
        with patch("app.middleware.auth_audit._rotator", FileLogRotator(LogRotationConfig(max_size_mb=0, compress=False))):
            threads = [threading.Thread(target=write, args=(thread,)) for thread in range(writers)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        archive_dir = tmp_audit_file.parent / "archive"
        files = [*sorted(archive_dir.glob("*")), tmp_audit_file]
        events = [json.loads(line) for path in files if path.exists() for line in path.read_text().splitlines()]
        written = {(event["meta"]["thread"], event["meta"]["n"]) for event in events}
        assert len(events) == writers * events_each
        assert written == {(thread, n) for thread in range(writers) for n in range(events_each)}
