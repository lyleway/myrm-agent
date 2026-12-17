"""Unit tests for the GitHub commit archive download and for how a pinned install chooses its transport.

[INPUT]
- myrm_agent_harness.agent.skills.market.installers.github_archive: `fetch_commit_files`
- myrm_agent_harness.agent.skills.market.installers.git_installer: `GitInstaller`

[OUTPUT]
- pytest suite: a public github.com repository comes back as the files of exactly the requested commit (paths relative
  to the repository root, top directory stripped, archive comment equal to the SHA); every other host and URL shape,
  and a 404, is left to git (`None`); a failed download, an oversized one, another commit and an unsafe archive all fail
  with a readable `ValueError`. `GitInstaller.download` fetches a pinned commit with git and touches the archive only
  where no git executable exists: then a public GitHub repository comes as its archive, any other repository reports
  the missing git, a failed archive download is reported as it is, a branch, tag or short SHA is never served as an
  archive, and nothing is written outside the work directory. The fetch is stubbed, so no network runs.

[POS]
myrm-agent-harness/tests/agent/skills/market/installers/test_github_archive.py
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from contextlib import AbstractContextManager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from myrm_agent_harness.agent.skills.market.installers.git_installer import GitInstaller, GitUnavailableError
from myrm_agent_harness.agent.skills.market.installers.github_archive import (
    ARCHIVE_TIMEOUT,
    MAX_ARCHIVE_BYTES,
    fetch_commit_files,
)
from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError

COMMIT = "0123456789abcdef0123456789abcdef01234567"
REPOSITORY = "https://github.com/owner/repo"
SKILL_MD = b"---\nname: Alpha\ndescription: does alpha\n---\n# Alpha\n"
_FETCH = "myrm_agent_harness.agent.skills.market.installers.github_archive.secure_get"
_ARCHIVE = "myrm_agent_harness.agent.skills.market.installers.git_installer.fetch_commit_files"
_SPAWN = "myrm_agent_harness.agent.skills.market.installers.git_installer.asyncio.create_subprocess_exec"


def _archive(files: dict[str, bytes], *, comment: str = COMMIT, top: str = f"repo-{COMMIT}") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(f"{top}/{path}" if top else path, content)
        archive.comment = comment.encode()
    return buffer.getvalue()


def _response(content: bytes = b"", status: int = 200) -> SimpleNamespace:
    return SimpleNamespace(status_code=status, content=content)


async def test_returns_the_files_of_the_commit_relative_to_the_repository_root() -> None:
    archive = _archive({"skills/pdf/SKILL.md": b"# pdf", "README.md": b"readme"})

    with patch(_FETCH, new=AsyncMock(return_value=_response(archive))) as fetch:
        files = await fetch_commit_files("https://github.com/owner/repo", COMMIT)

    assert files == {"skills/pdf/SKILL.md": b"# pdf", "README.md": b"readme"}
    assert fetch.await_args is not None
    assert fetch.await_args.args == (f"https://codeload.github.com/owner/repo/zip/{COMMIT}",)
    assert fetch.await_args.kwargs == {"timeout": ARCHIVE_TIMEOUT, "max_content_length": MAX_ARCHIVE_BYTES}


@pytest.mark.parametrize(
    "url",
    ["https://github.com/owner/repo", "https://github.com/owner/repo.git", "https://github.com/owner/repo/"],
)
async def test_every_spelling_of_a_repository_url_fetches_the_same_archive(url: str) -> None:
    with patch(_FETCH, new=AsyncMock(return_value=_response(_archive({"SKILL.md": b"x"})))) as fetch:
        await fetch_commit_files(url, COMMIT)

    assert fetch.await_args is not None
    assert fetch.await_args.args == (f"https://codeload.github.com/owner/repo/zip/{COMMIT}",)


@pytest.mark.parametrize(
    "url",
    [
        "https://gitlab.com/owner/repo",
        "http://github.com/owner/repo",
        "git@github.com:owner/repo.git",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/../repo",
        "https://github.com/owner/..",
        "https://example.invalid/github.com/owner/repo",
        "/srv/repositories/repo",
        "-https://github.com/owner/repo",
    ],
)
async def test_a_url_that_is_not_a_plain_github_repository_is_left_to_git(url: str) -> None:
    with patch(_FETCH, new=AsyncMock()) as fetch:
        assert await fetch_commit_files(url, COMMIT) is None

    fetch.assert_not_awaited()


@pytest.mark.parametrize(
    "commit",
    ["main", COMMIT.upper(), COMMIT[:12], f"{COMMIT}/../x", f"../{COMMIT[3:]}", ""],
    ids=["branch", "uppercase", "short", "path-suffix", "path-prefix", "empty"],
)
async def test_a_commit_that_is_not_a_full_lowercase_sha_never_reaches_the_url(commit: str) -> None:
    with patch(_FETCH, new=AsyncMock()) as fetch, pytest.raises(ValueError, match="full lowercase SHA"):
        await fetch_commit_files("https://github.com/owner/repo", commit)

    fetch.assert_not_awaited()


async def test_a_private_or_unknown_repository_or_commit_is_left_to_git() -> None:
    with patch(_FETCH, new=AsyncMock(return_value=_response(status=404))):
        assert await fetch_commit_files("https://github.com/owner/repo", COMMIT) is None


async def test_any_other_http_status_fails_readably() -> None:
    with (
        patch(_FETCH, new=AsyncMock(return_value=_response(status=503))),
        pytest.raises(ValueError, match="GitHub archive download failed: HTTP 503"),
    ):
        await fetch_commit_files("https://github.com/owner/repo", COMMIT)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (httpx.ConnectTimeout(""), r"ConnectTimeout$"),
        (httpx.ConnectError("name resolution failed"), r"ConnectError: name resolution failed$"),
    ],
    ids=["no-message", "message"],
)
async def test_a_network_failure_fails_readably(error: httpx.HTTPError, reason: str) -> None:
    with (
        patch(_FETCH, new=AsyncMock(side_effect=error)),
        pytest.raises(ValueError, match=rf"GitHub archive download failed: {reason}"),
    ):
        await fetch_commit_files("https://github.com/owner/repo", COMMIT)


async def test_an_oversized_archive_fails_readably() -> None:
    with (
        patch(_FETCH, new=AsyncMock(side_effect=ContentTooLargeError("too big"))),
        pytest.raises(ValueError, match="larger than 52428800 bytes"),
    ):
        await fetch_commit_files("https://github.com/owner/repo", COMMIT)


async def test_an_archive_of_another_commit_is_refused() -> None:
    other = "f" * 40

    with (
        patch(_FETCH, new=AsyncMock(return_value=_response(_archive({"SKILL.md": b"x"}, comment=other)))),
        pytest.raises(ValueError, match=f"is commit '{other}', not the requested {COMMIT}"),
    ):
        await fetch_commit_files("https://github.com/owner/repo", COMMIT)


async def test_a_body_that_is_not_a_zip_is_refused() -> None:
    with (
        patch(_FETCH, new=AsyncMock(return_value=_response(b"<html>rate limited</html>"))),
        pytest.raises(ValueError, match="not a valid ZIP"),
    ):
        await fetch_commit_files("https://github.com/owner/repo", COMMIT)


async def test_an_archive_entry_leaving_the_repository_is_dropped() -> None:
    archive = _archive({"SKILL.md": b"# skill", "../escape.txt": b"x"})

    with patch(_FETCH, new=AsyncMock(return_value=_response(archive))):
        files = await fetch_commit_files("https://github.com/owner/repo", COMMIT)

    assert files == {"SKILL.md": b"# skill"}


async def test_a_zip_bomb_is_refused() -> None:
    archive = _archive({"data.bin": b"\0" * (4 * 1024 * 1024)})

    with (
        patch(_FETCH, new=AsyncMock(return_value=_response(archive))),
        pytest.raises(ValueError, match=r"(?i)compression ratio"),
    ):
        await fetch_commit_files("https://github.com/owner/repo", COMMIT)


def _without_git() -> AbstractContextManager[AsyncMock]:
    """Make every attempt to start a process fail the way a missing git executable does."""
    return patch(_SPAWN, new=AsyncMock(side_effect=FileNotFoundError(2, "No such file or directory")))


class TestPinnedCommitTransport:
    @pytest.mark.asyncio
    async def test_with_git_a_pinned_commit_is_fetched_by_git_and_never_as_an_archive(self) -> None:
        async def _fake_fetch(_self: object, url: str, target: Path, commit: str) -> str:
            (target / "skills/pdf").mkdir(parents=True)
            (target / "skills/pdf/SKILL.md").write_bytes(SKILL_MD)
            return commit

        with (
            patch(_ARCHIVE, new=AsyncMock()) as fetch,
            patch.object(GitInstaller, "_git_fetch_commit", new=_fake_fetch),
        ):
            result = await GitInstaller().download(REPOSITORY, "skills/pdf", ref=COMMIT)

        fetch.assert_not_awaited()
        assert result.files == {"SKILL.md": SKILL_MD}
        assert result.revision is not None
        assert result.revision.commit == COMMIT

    @pytest.mark.asyncio
    async def test_without_git_a_pinned_github_commit_installs_from_its_archive(self) -> None:
        files = {"skills/pdf/SKILL.md": SKILL_MD, "skills/pdf/data.txt": b"data", "README.md": b"readme"}

        with _without_git(), patch(_ARCHIVE, new=AsyncMock(return_value=files)) as fetch:
            result = await GitInstaller().download(REPOSITORY, "skills/pdf", ref=COMMIT.upper())

        fetch.assert_awaited_once_with(REPOSITORY, COMMIT)
        assert result.files == {"SKILL.md": SKILL_MD, "data.txt": b"data"}
        assert result.revision is not None
        assert result.revision.commit == COMMIT

    @pytest.mark.asyncio
    async def test_without_git_a_repository_the_archive_cannot_serve_reports_the_missing_git(self) -> None:
        with (
            _without_git(),
            patch(_ARCHIVE, new=AsyncMock(return_value=None)),
            pytest.raises(GitUnavailableError, match="git executable could not be started"),
        ):
            await GitInstaller().download(REPOSITORY, ref=COMMIT)

    @pytest.mark.asyncio
    async def test_without_git_a_failed_archive_download_is_reported_as_it_is(self) -> None:
        with (
            _without_git(),
            patch(_ARCHIVE, new=AsyncMock(side_effect=ValueError("GitHub archive download failed: HTTP 503"))),
            pytest.raises(ValueError, match="HTTP 503"),
        ):
            await GitInstaller().download(REPOSITORY, ref=COMMIT)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "ref", [None, "main", "v1.2.0", COMMIT[:12]], ids=["default", "branch", "tag", "short-sha"]
    )
    async def test_without_git_only_a_full_commit_sha_can_come_as_an_archive(self, ref: str | None) -> None:
        with (
            _without_git(),
            patch(_ARCHIVE, new=AsyncMock()) as fetch,
            pytest.raises(GitUnavailableError, match="Git clone failed"),
        ):
            await GitInstaller().download(REPOSITORY, ref=ref)

        fetch.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_an_archive_that_cannot_be_laid_out_as_a_tree_is_a_readable_failure(self) -> None:
        with (
            _without_git(),
            patch(_ARCHIVE, new=AsyncMock(return_value={"a": b"file", "a/b": b"below the file"})),
            pytest.raises(ValueError, match=r"GitHub archive cannot be unpacked at a/b"),
        ):
            await GitInstaller().download(REPOSITORY, ref=COMMIT)

    @pytest.mark.asyncio
    async def test_an_archive_path_leaving_the_work_directory_is_refused(self, tmp_path: Path) -> None:
        work = tmp_path / "work"
        work.mkdir()

        with (
            _without_git(),
            patch.object(tempfile, "tempdir", str(work)),
            patch(_ARCHIVE, new=AsyncMock(return_value={"SKILL.md": SKILL_MD, "../escape.txt": b"x"})),
            pytest.raises(ValueError, match="Path traversal detected"),
        ):
            await GitInstaller().download(REPOSITORY, ref=COMMIT)

        # Neither the work directory nor a file written beside it survives.
        assert list(work.iterdir()) == []
