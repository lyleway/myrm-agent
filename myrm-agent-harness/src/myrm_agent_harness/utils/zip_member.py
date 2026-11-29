"""Read one member of a ZIP archive without letting its stream outgrow what the entry declares.

[INPUT]
- zipfile::ZipFile (POS: the archive the member is read from)

[OUTPUT]
- read_declared_size: the bytes of one member, held to the size its entry declares

[POS]
``ZipFile.read`` asks the decompressor for up to a gigabyte per call and cuts the result to the declared size afterwards, so an
entry that declares 1,000 bytes and inflates to 200 MB allocates 200 MB (a 459 MB peak) before the cut, from an archive of 200 KB.
Callers that compare the declared size with a limit read through this function, so the allocation never exceeds the number they
checked.
"""

from __future__ import annotations

import zipfile


def read_declared_size(archive: zipfile.ZipFile, member: str | zipfile.ZipInfo) -> bytes:
    """Return the member's bytes, reading no more than its entry declares.

    The CRC check still runs whenever the stream ends within the declared size, so an honest member behaves exactly as with
    ``ZipFile.read``.
    """
    info = archive.getinfo(member) if isinstance(member, str) else member
    with archive.open(info) as stream:
        return stream.read(info.file_size)
