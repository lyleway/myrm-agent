"""GitHub commit archive: the files of one commit, downloaded without git.

GitHub serves any commit of a public repository as a zip whose comment is the commit id, so the download is
content-addressed and is checked against the requested SHA without running a git command. A repository on another host,
and a private or unknown one (GitHub answers 404), is not served this way. The archive follows the repository's
``export-ignore`` rules, and the extractor judges the whole repository against its entry-count, size and
compression-ratio limits and refuses an executable binary anywhere in it, so a repository over those limits cannot be
installed this way.

[INPUT]
- core.security.http.secure_fetch::secure_get, ContentTooLargeError (POS: SSRF-protected download with a size cap)
- backends.skills.scanning::safe_extract_zip (POS: ZIP extraction with zip-bomb, path-traversal, symlink and executable-binary defences)

[OUTPUT]
- fetch_commit_files(): the files of a public github.com repository at one full commit SHA, or None when only git can serve the request
- ARCHIVE_TIMEOUT, MAX_ARCHIVE_BYTES: the limits of the download

[POS]
Git-free transport of a commit-pinned skill install for an environment without a git executable (a slim container
image). The git installer asks git first and comes here only when no git executable can be started.
"""

from __future__ import annotations

import asyncio
import io
import re
import zipfile

import httpx

from myrm_agent_harness.backends.skills.scanning import safe_extract_zip
from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError, secure_get

ARCHIVE_TIMEOUT = 60.0
# The extractor refuses more than this once unpacked, so a larger download could not be installed anyway.
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024

# Both segments start with an alphanumeric, so ``.`` and ``..`` can never address another path on the archive host.
_GITHUB_REPOSITORY = re.compile(
    r"https://github\.com/(?P<owner>[A-Za-z0-9][A-Za-z0-9._-]*)/(?P<repo>[A-Za-z0-9][A-Za-z0-9._-]*?)(?:\.git)?/?"
)
_COMMIT_SHA = re.compile(r"[0-9a-f]{40}")


async def fetch_commit_files(repository_url: str, commit: str) -> dict[str, bytes] | None:
    """The files of ``commit`` (a full lowercase SHA) in a public GitHub repository, without git.

    Paths are relative to the repository root. Returns ``None`` when only git can serve the request: the URL is not a
    plain github.com repository URL, or GitHub answers 404 (a private or unknown repository or commit), which git can
    still try with the user's credentials.

    Raises:
        ValueError: ``commit`` is not a full lowercase SHA (it becomes part of the URL), the download failed, is
            larger than ``MAX_ARCHIVE_BYTES``, is not the requested commit, or fails the ZIP safety checks
            (``ArchiveSecurityError``, which the install step words for the user).
    """
    if _COMMIT_SHA.fullmatch(commit) is None:
        raise ValueError(f"A commit archive is addressed by a full lowercase SHA, not {commit!r}")
    match = _GITHUB_REPOSITORY.fullmatch(repository_url)
    if match is None:
        return None
    url = f"https://codeload.github.com/{match['owner']}/{match['repo']}/zip/{commit}"
    try:
        response = await secure_get(url, timeout=ARCHIVE_TIMEOUT, max_content_length=MAX_ARCHIVE_BYTES)
    except ContentTooLargeError as error:
        raise ValueError(f"GitHub archive of {repository_url} is larger than {MAX_ARCHIVE_BYTES} bytes") from error
    except httpx.HTTPError as error:
        reason = f"{type(error).__name__}: {error}" if str(error) else type(error).__name__
        raise ValueError(f"GitHub archive download failed: {reason}") from error
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise ValueError(f"GitHub archive download failed: HTTP {response.status_code}")
    # Unpacking up to the size limit is CPU and memory work; keep it off the event loop.
    return await asyncio.to_thread(_unpack, response.content, commit)


def _unpack(archive: bytes, commit: str) -> dict[str, bytes]:
    _require_commit(archive, commit)
    return safe_extract_zip(archive, strip_top_dir=True)


def _require_commit(archive: bytes, commit: str) -> None:
    """GitHub writes the commit id into the archive's comment; any other comment means these are not the requested files."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            archived = zipped.comment.decode("ascii", errors="replace")
    except zipfile.BadZipFile as error:
        raise ValueError("GitHub archive is not a valid ZIP file") from error
    if archived != commit:
        raise ValueError(f"GitHub archive is commit {archived!r}, not the requested {commit}")
