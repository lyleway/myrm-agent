"""Log rotation keeps every archive it writes and retention removes only the archives that expired.

Covers:
- two rotations of one file within a second keep both archives, so no archive name is reused
- retention recognises the archive stamp of every log suffix, in the name format with and without microseconds, and
  keeps the archives that have not expired and every file that is not an archive
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from myrm_agent_harness.utils.log_rotation import FileLogRotator, LogRotationConfig


def test_two_rotations_within_one_second_keep_both_archives(tmp_path: Path) -> None:
    rotator = FileLogRotator(LogRotationConfig(compress=False))
    log = tmp_path / "audit.jsonl"
    log.write_text("first\n", encoding="utf-8")
    rotator.rotate(log)
    log.write_text("second\n", encoding="utf-8")
    rotator.rotate(log)

    archives = sorted((tmp_path / "archive").iterdir())
    assert sorted(path.read_text(encoding="utf-8") for path in archives) == ["first\n", "second\n"]


def test_retention_removes_expired_archives_and_keeps_every_other_file(tmp_path: Path) -> None:
    archive = tmp_path / "archive"
    archive.mkdir()
    expired = (
        "auth_audit_20260101_000000_000001.jsonl.gz",
        "auth_audit_20251231_235959.jsonl",
        "app_20260101_000000.log.gz",
    )
    fresh = "auth_audit_20261228_120000_000002.jsonl.gz"
    # Old but not an archive: the archive stamp is what retention matches, so this file stays.
    old_other = "notes.txt"
    long_ago = time.time() - 40 * 86400
    for name in (*expired, old_other):
        (archive / name).write_bytes(b"old")
        os.utime(archive / name, (long_ago, long_ago))
    (archive / fresh).write_bytes(b"fresh")

    FileLogRotator(LogRotationConfig()).cleanup_old_logs(archive, retention_days=30)

    assert sorted(path.name for path in archive.iterdir()) == sorted((fresh, old_other))
