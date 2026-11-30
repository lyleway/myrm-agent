"""``refuse_lookups`` refuses a path and everything below it, answers every other lookup as the host does, and is gone
with the test."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from tests.support.refused_lookups import refuse_lookups


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    """A directory to refuse (with a file in it) and a sibling whose name only starts like the refused one."""
    refused = tmp_path / "private"
    (refused / "inner").mkdir(parents=True)
    (refused / "inner" / "note.txt").write_text("note", encoding="utf-8")
    readable = tmp_path / "private-notes"
    readable.mkdir()
    return refused, readable


def test_the_refused_path_and_everything_below_it_raise_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused, _ = _tree(tmp_path)
    refuse_lookups(monkeypatch, refused)

    for path in (refused, refused / "inner", refused / "missing"):
        with pytest.raises(PermissionError) as refusal:
            os.stat(path)
        assert refusal.value.errno == errno.EACCES
    with pytest.raises(PermissionError):
        (refused / "inner").stat()


def test_the_probes_of_os_path_answer_false_where_the_lookup_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused, readable = _tree(tmp_path)
    refuse_lookups(monkeypatch, refused)

    assert not os.path.isdir(refused)
    assert not os.path.isfile(refused / "inner" / "note.txt")
    assert os.path.isdir(readable)


def test_a_name_that_only_starts_like_the_refused_one_is_not_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused, readable = _tree(tmp_path)
    refuse_lookups(monkeypatch, refused)

    assert os.stat(readable).st_mtime > 0


def test_a_path_given_as_bytes_is_judged_by_its_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    refused, readable = _tree(tmp_path)
    refuse_lookups(monkeypatch, refused)

    with pytest.raises(PermissionError):
        os.stat(os.fsencode(refused / "inner"))
    assert os.stat(os.fsencode(readable)).st_mtime > 0


def test_a_file_descriptor_is_never_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    refused, _ = _tree(tmp_path)
    descriptor = os.open(refused / "inner" / "note.txt", os.O_RDONLY)
    try:
        refuse_lookups(monkeypatch, refused)

        assert os.stat(descriptor).st_size == len("note")
    finally:
        os.close(descriptor)


def test_the_host_answers_again_when_the_patch_ends(tmp_path: Path) -> None:
    refused, _ = _tree(tmp_path)
    host_isdir = os.path.isdir

    with pytest.MonkeyPatch.context() as patch:
        refuse_lookups(patch, refused)
        with pytest.raises(PermissionError):
            os.stat(refused)

    assert os.stat(refused).st_mtime > 0
    assert os.path.isdir is host_isdir
    assert os.path.isdir(refused)
