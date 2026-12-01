"""Every reference kind through the @-mention context builder: refusals, budgets and inlining.

[INPUT]
- app.services.agent.params.mention (POS: mention context builder)
- myrm_agent_harness path security / web fetch (POS: patched collaborators)

[OUTPUT]
- One test per refusal, truncation and inline branch of ``_build_mention_reference_context`` for the git, folder, URL,
  workspace file, upload, wiki, prior chat and artifact kinds

[POS]
The builder answers with an XML refusal instead of raising; these tests pin every refusal branch of the assembled
context, so a regression that turns a refusal into an exception (or a silent drop) fails here.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.agent.params import mention
from app.services.agent.params.mention.references import artifact_range as mention_artifact_range
from app.services.agent.params.mention.references import folder as mention_folder
from app.services.agent.params.mention.references import git as mention_git
from app.services.agent.params.mention.references import prior_chat as mention_prior_chat
from app.services.agent.params.mention.references import stored_file as mention_stored_file
from app.services.agent.params.mention.references import url as mention_url
from app.services.agent.params.mention.references import wiki as mention_wiki
from app.services.agent.params.models import MentionReferenceRequest

_PATH_SECURITY = "myrm_agent_harness.agent.security.path_security"


def _context_refs(*refs: MentionReferenceRequest) -> list[MentionReferenceRequest]:
    return list(refs)


def _plain_git_argv(args: Sequence[str], *, repo_dir: str) -> list[str]:
    """Stands in for the hardening query, which would otherwise consume the stubbed ``subprocess.run``."""
    return ["git", *args]


@pytest.mark.asyncio
async def test_fetch_url_content_returns_the_page_text(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Engine:
        async def crawl(self, url: str) -> SimpleNamespace:
            return SimpleNamespace(page_content="  hello  ")

    monkeypatch.setattr("myrm_agent_harness.toolkits.web_fetch.engine.FetchEngine", _Engine)

    assert await mention._fetch_url_content("https://example.com") == "hello"


@pytest.mark.asyncio
async def test_fetch_url_content_returns_empty_when_the_fetch_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Engine:
        async def crawl(self, url: str) -> SimpleNamespace:
            raise RuntimeError("blocked")

    monkeypatch.setattr("myrm_agent_harness.toolkits.web_fetch.engine.FetchEngine", _Engine)

    assert await mention._fetch_url_content("https://example.com") == ""


@pytest.mark.asyncio
async def test_context_reports_a_staged_diff_too_large(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_git, "_get_git_staged_diff", lambda workspace: "x" * 32)
    monkeypatch.setattr(mention_git, "_MENTION_MAX_TOTAL_BYTES", 1)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="git_staged", label="@staged")), str(tmp_path)
    )

    assert "Diff too large" in part


@pytest.mark.asyncio
async def test_context_inlines_an_unstaged_diff(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_git, "hardened_git_argv", _plain_git_argv)
    monkeypatch.setattr(
        mention_git.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="diff --git a b\n+x", stderr=""),
    )

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="git_diff", label="@diff")), str(tmp_path)
    )

    assert "git-diff" in part
    assert "+x" in part


@pytest.mark.asyncio
async def test_context_reports_an_unstaged_diff_too_large(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_git, "hardened_git_argv", _plain_git_argv)
    monkeypatch.setattr(
        mention_git.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="x" * 32, stderr=""),
    )
    monkeypatch.setattr(mention_git, "_MENTION_MAX_TOTAL_BYTES", 1)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="git_diff", label="@diff")), str(tmp_path)
    )

    assert "Diff too large" in part


@pytest.mark.asyncio
async def test_context_reports_a_failed_unstaged_diff(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _raise(*args: object, **kwargs: object) -> object:
        raise RuntimeError("git boom")

    monkeypatch.setattr(mention_git.subprocess, "run", _raise)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="git_diff", label="@diff")), str(tmp_path)
    )

    assert 'error="git diff failed"' in part


@pytest.mark.asyncio
async def test_context_reports_a_folder_outside_the_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _raise(base: object, rel: object) -> object:
        raise ValueError("outside")

    monkeypatch.setattr(f"{_PATH_SECURITY}.safe_join_path", _raise)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="workspace_folder", path="../etc", label="@folder:../etc")),
        str(tmp_path),
    )

    assert "path outside workspace" in part


@pytest.mark.asyncio
async def test_context_denies_a_sensitive_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "secrets"
    folder.mkdir()
    monkeypatch.setattr(f"{_PATH_SECURITY}.is_sensitive_file", lambda path: True)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="workspace_folder", path="secrets", label="@folder:secrets")),
        str(tmp_path),
    )

    assert "access denied" in part


@pytest.mark.asyncio
async def test_context_reports_a_folder_tree_too_large(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "a.py").write_text("x", encoding="utf-8")
    monkeypatch.setattr(mention_folder, "_MENTION_MAX_TOTAL_BYTES", 1)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="workspace_folder", path="src", label="@folder:src")),
        str(tmp_path),
    )

    assert "Tree too large" in part


@pytest.mark.asyncio
async def test_context_reports_url_content_too_large(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_url, "_fetch_url_content", AsyncMock(return_value="x" * 32))
    monkeypatch.setattr(mention_url, "_MENTION_MAX_TOTAL_BYTES", 1)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="url", url="https://example.com", label="@url:example")),
        str(tmp_path),
    )

    assert "Content too large" in part


@pytest.mark.asyncio
async def test_context_reports_a_failed_url_fetch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_url, "_fetch_url_content", AsyncMock(return_value=""))

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="url", url="https://example.com", label="@url:example")),
        str(tmp_path),
    )

    assert "failed to fetch URL" in part


@pytest.mark.asyncio
async def test_context_inlines_url_content(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_url, "_fetch_url_content", AsyncMock(return_value="page text"))

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="url", url="https://example.com", label="@url:example")),
        str(tmp_path),
    )

    assert "page text" in part


@pytest.mark.asyncio
async def test_context_requires_a_workspace_file_path(tmp_path: Path) -> None:
    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="workspace_file", label="@file")), str(tmp_path)
    )

    assert "missing path" in part


@pytest.mark.asyncio
async def test_context_rejects_a_workspace_file_outside_the_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _raise(base: object, rel: object) -> object:
        raise ValueError("outside")

    monkeypatch.setattr(f"{_PATH_SECURITY}.safe_join_path", _raise)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="workspace_file", path="../etc/passwd", label="passwd")),
        str(tmp_path),
    )

    assert "path outside workspace" in part


@pytest.mark.asyncio
async def test_context_resolves_stored_upload_references(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_stored_file, "_stored_file_part", AsyncMock(return_value=("<part>stored</part>", 7)))

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="uploaded_file", file_id="f1", label="scan.pdf")), str(tmp_path)
    )

    assert "stored" in part


@pytest.mark.asyncio
async def test_context_reports_a_wiki_concept_without_a_name(tmp_path: Path) -> None:
    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="wiki_concept")), str(tmp_path)
    )

    assert "missing concept_name" in part


@pytest.mark.asyncio
async def test_context_resolves_a_wiki_concept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_wiki, "_wiki_concept_part", AsyncMock(return_value=("<part>concept</part>", 3)))

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="wiki_concept", concept_name="c", label="@wiki:c")), str(tmp_path)
    )

    assert "concept" in part


@pytest.mark.asyncio
async def test_context_requires_a_wiki_raw_file_id(tmp_path: Path) -> None:
    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="wiki_raw_file", label="@raw")), str(tmp_path)
    )

    assert "missing file_id or path" in part


@pytest.mark.asyncio
async def test_context_resolves_a_wiki_raw_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_wiki, "_wiki_raw_file_part", AsyncMock(return_value=("<part>raw</part>", 3)))

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="wiki_raw_file", file_id="notes.md", label="@raw:notes")),
        str(tmp_path),
    )

    assert "raw" in part


@pytest.mark.asyncio
async def test_context_requires_a_prior_chat_id(tmp_path: Path) -> None:
    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="prior_chat", label="@chat")), str(tmp_path)
    )

    assert "missing chat_id" in part


@pytest.mark.asyncio
async def test_context_resolves_a_prior_chat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_prior_chat, "_prior_chat_part", AsyncMock(return_value=("<part>chat</part>", 3)))

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="prior_chat", path="chat-1", label="@chat:chat-1")),
        str(tmp_path),
    )

    assert "chat" in part


@pytest.mark.asyncio
async def test_context_reports_an_empty_artifact_selection(tmp_path: Path) -> None:
    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="artifact_range", label="selection", range="1-2")), str(tmp_path)
    )

    assert "empty selection" in part


@pytest.mark.asyncio
async def test_context_inlines_an_artifact_selection(tmp_path: Path) -> None:
    part, _warnings, total_bytes = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="artifact_range", content="chosen lines", label="selection", range="1-2")),
        str(tmp_path),
    )

    assert "chosen lines" in part
    assert total_bytes > 0


@pytest.mark.asyncio
async def test_context_reports_an_artifact_selection_too_large(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mention_artifact_range, "_can_inline", lambda *args: False)

    part, _warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="artifact_range", content="x" * 16, label="selection")),
        str(tmp_path),
    )

    assert "Selection too large" in part


@pytest.mark.asyncio
async def test_context_reports_an_unsupported_reference(tmp_path: Path) -> None:
    ref = MentionReferenceRequest.model_construct(type="mystery", label="mystery")

    part, _warnings, _tokens = await mention._build_mention_reference_context([ref], str(tmp_path))

    assert "unsupported reference" in part


@pytest.mark.asyncio
async def test_context_warns_when_the_hard_token_limit_is_exceeded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    monkeypatch.setattr("myrm_agent_harness.utils.text_utils.get_token_count", lambda text: 100)

    _part, warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="workspace_file", path="note.txt", label="note.txt")),
        str(tmp_path),
        max_context_tokens=100,
    )

    assert warnings and "50% limit" in warnings[0]


@pytest.mark.asyncio
async def test_context_warns_when_the_soft_token_limit_is_exceeded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")
    monkeypatch.setattr("myrm_agent_harness.utils.text_utils.get_token_count", lambda text: 10)

    _part, warnings, _tokens = await mention._build_mention_reference_context(
        _context_refs(MentionReferenceRequest(type="workspace_file", path="note.txt", label="note.txt")),
        str(tmp_path),
        max_context_tokens=30,
    )

    assert warnings and "25% soft limit" in warnings[0]
