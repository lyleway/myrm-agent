"""The registry of kept sandboxes: what it records is read back exactly, and a damaged file reads as empty with a WARNING."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from app.config.settings import settings
from app.services.infra import kept_sandboxes


@pytest.fixture
def registry_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings.database, "harness_dir", str(tmp_path))
    return tmp_path


def test_keep_and_release_round_trip_leaves_no_staged_file(registry_dir: Path) -> None:
    kept_sandboxes.keep({"chat_a", "chat_b"})
    kept_sandboxes.keep(["chat_c"])
    kept_sandboxes.release(["chat_a"])

    assert kept_sandboxes.kept_names() == {"chat_b", "chat_c"}
    assert not (registry_dir / "kept_sandboxes.json.tmp").exists()


def test_a_missing_registry_reads_as_empty(registry_dir: Path) -> None:
    assert kept_sandboxes.kept_names() == frozenset()


@pytest.mark.parametrize("damaged", [b"{not json", b'{"chat_a": true}', b'["chat_a", 3]', b"\xff\xfe\x00"])
def test_a_damaged_registry_reads_as_empty_with_a_warning(
    registry_dir: Path, caplog: pytest.LogCaptureFixture, damaged: bytes
) -> None:
    (registry_dir / "kept_sandboxes.json").write_bytes(damaged)

    with caplog.at_level(logging.WARNING, logger="app.services.infra.kept_sandboxes"):
        assert kept_sandboxes.kept_names() == frozenset()

    assert [record.levelname for record in caplog.records] == ["WARNING"]
