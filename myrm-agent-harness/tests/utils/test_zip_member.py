"""read_declared_size reads a member like ZipFile.read, and never allocates beyond the size its entry declares."""

from __future__ import annotations

import io
import zipfile

import pytest

from myrm_agent_harness.utils.zip_member import read_declared_size
from tests.support.allocation_peak import peak_allocation
from tests.support.zip_fixtures import build_zip, padded_member_lie, scramble_stream

_MEMBER = "payload.bin"
_CONTENT = b"declared prefix " * 64
_UNPACKED = 64 * 1024 * 1024  # what the lying member really inflates to
_BUDGET = 4 * 1024 * 1024  # an honest read of a 1 KiB member stays far below this


@pytest.mark.parametrize("method", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_an_honest_member_reads_like_zipfile_read(method: int) -> None:
    archive = zipfile.ZipFile(io.BytesIO(build_zip({"a.txt": _CONTENT, "empty.txt": b""}, method=method)))

    assert read_declared_size(archive, "a.txt") == archive.read("a.txt") == _CONTENT
    assert read_declared_size(archive, "empty.txt") == b""


def test_a_member_is_read_through_its_own_entry_when_a_name_repeats() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as writer:
        writer.writestr("dup.txt", b"first")
        with pytest.warns(UserWarning, match="Duplicate name"):
            writer.writestr("dup.txt", b"second")
    archive = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
    first, second = archive.infolist()

    assert read_declared_size(archive, first) == b"first"
    assert read_declared_size(archive, second) == b"second"


def test_a_stream_that_outgrows_its_entry_is_cut_at_the_declared_size_without_inflating_the_rest() -> None:
    archive = zipfile.ZipFile(io.BytesIO(padded_member_lie(_MEMBER, _CONTENT, _UNPACKED)))

    data, peak = peak_allocation(lambda: read_declared_size(archive, _MEMBER))

    assert data == _CONTENT
    assert peak < _BUDGET


def test_the_fixture_is_a_lie_that_zipfile_read_inflates_in_full() -> None:
    """The control: without it a green run above could mean the fixture stopped being hostile."""
    archive = zipfile.ZipFile(io.BytesIO(padded_member_lie(_MEMBER, _CONTENT, _UNPACKED)))

    data, peak = peak_allocation(lambda: archive.read(_MEMBER))

    assert data == _CONTENT
    assert peak > _UNPACKED // 2


def test_a_damaged_stream_still_fails_the_crc_check() -> None:
    damaged = scramble_stream(build_zip({_MEMBER: _CONTENT}, method=zipfile.ZIP_STORED), _MEMBER, at=3)
    archive = zipfile.ZipFile(io.BytesIO(damaged))

    with pytest.raises(zipfile.BadZipFile, match="Bad CRC-32"):
        read_declared_size(archive, _MEMBER)
