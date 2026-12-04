"""The branches of the enrichment stage: what it appends, what it skips and what a failing step costs.

[INPUT]
- app.services.agent.params.enrichment::enrich_query (POS: enrichment stage under test)
- app.services.agent.params.models::AgentRequest, MentionReferenceRequest (POS: request DTO and its references)
- app.services.agent.params.reference_warnings::ContextReferenceWarning (POS: user-facing notice of a turn's @ references)
- tests.support.oversized_paste (POS: text sized from the limit that parks it)

[OUTPUT]
- Pins that the stage announces @-mentioned agents in a copy of the query, reports the references it skipped, tells an
  @url reference whether the turn's agent can fetch it, puts a stored file its block could not carry into the workspace
  and lists it (or names it as a file with no path there when the copy is not made), parks an oversized query and keeps
  the turn alive when a step that may fail (upload sync, agent lookup, sweep) does

[POS]
`enrich_query` is the one place where server-side blocks reach the model as part of the user message. A failing step
costs its own block and never the turn, and the query the stored draft holds comes out of every branch untouched.
"""

from __future__ import annotations

import copy
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.agent.context_guard import KEPT_SPILLOVER_DIR

from app.services.agent.params.conversion.chat_context import ChatContext
from app.services.agent.params.enrichment import enrich_query, upload_sync
from app.services.agent.params.models import AgentRequest, MentionReferenceRequest
from app.services.agent.params.reference_warnings import ContextReferenceWarning
from app.services.chat.context_bomb_guard import ContextBombDefenseService
from tests.support.oversized_paste import paste_over_the_limit

_PIPELINE = "app.services.agent.params.enrichment.pipeline"
_UPLOAD_SYNC = "app.services.agent.params.enrichment.upload_sync"
_AGENT_LOOKUP = "app.services.agent.agent_service.AgentService.get_agent_by_id"
_IMAGE: dict[str, object] = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
_STUB_PATH = re.compile(r'<file_spillover path="([^"]+)"')


def _request(**fields: object) -> AgentRequest:
    return AgentRequest.model_validate({"message_id": "msg-enrich", "chat_id": "chat-enrich", **fields})


def _agent(display_name: str | None, description: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(display_name=display_name, description=description)


class TestMentionedAgents:
    async def test_they_are_announced_in_a_copy_of_the_query_and_join_the_subagents(self) -> None:
        query: list[dict[str, object]] = [{"type": "text", "text": "plan the launch"}, dict(_IMAGE)]
        request = _request(query=query, mentioned_agent_ids=["a1", "a2", "a3"])
        before = copy.deepcopy(request.query)
        agents = {"a1": _agent("Analyst", "Reads the numbers"), "a2": _agent("Reviewer"), "a3": _agent(None)}

        with patch(_AGENT_LOOKUP, new=AsyncMock(side_effect=agents.get)):
            enriched = await enrich_query(request, ChatContext(), None)

        assert request.query == before
        assert isinstance(enriched.query, list)
        assert enriched.query[:2] == before
        directive = str(enriched.query[2]["text"])
        assert "Analyst, Reviewer" in directive
        assert "delegate_task" in directive
        assert enriched.jit_subagents == {
            "a1": {"name": "Analyst", "description": "Reads the numbers", "agent_id": "a1"},
            "a2": {"name": "Reviewer", "description": "Mentioned agent", "agent_id": "a2"},
        }

    async def test_they_are_announced_after_a_plain_text_query(self) -> None:
        request = _request(query="plan the launch", mentioned_agent_ids=["a1"])

        with patch(_AGENT_LOOKUP, new=AsyncMock(return_value=_agent("Analyst"))):
            enriched = await enrich_query(request, ChatContext(), None)

        assert isinstance(enriched.query, str)
        assert enriched.query.startswith("plan the launch\n\n[System Directive:")
        assert "Analyst" in enriched.query
        assert request.query == "plan the launch"

    async def test_agents_that_cannot_be_found_leave_the_query_as_it_is(self) -> None:
        request = _request(query="plan the launch", mentioned_agent_ids=["gone"])

        with patch(_AGENT_LOOKUP, new=AsyncMock(return_value=None)):
            enriched = await enrich_query(request, ChatContext(), None)

        assert enriched.query == "plan the launch"
        assert not enriched.jit_subagents

    async def test_a_failing_lookup_costs_the_directive_and_not_the_turn(self, caplog: pytest.LogCaptureFixture) -> None:
        request = _request(query="plan the launch", mentioned_agent_ids=["a1"])

        with (
            patch(_AGENT_LOOKUP, new=AsyncMock(side_effect=RuntimeError("database offline"))),
            caplog.at_level(logging.WARNING, logger=_PIPELINE),
        ):
            enriched = await enrich_query(request, ChatContext(), None)

        assert enriched.query == "plan the launch"
        assert "Failed to inject mentioned agents directive: database offline" in caplog.text


class TestReferencesAndUploads:
    async def test_workspace_references_without_a_workspace_are_reported_and_skipped(self) -> None:
        reference = MentionReferenceRequest(type="workspace_file", path="note.txt", label="note.txt")
        request = _request(query="read it", mention_references=[reference])

        enriched = await enrich_query(request, ChatContext(), None)

        assert enriched.query == "read it"
        assert enriched.mention_warnings == [ContextReferenceWarning("workspace_unavailable")]

    async def test_a_failing_upload_sync_costs_the_uploaded_files_block_and_not_the_turn(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        request = _request(query="read it", uploaded_file_ids=["f1"])

        with (
            patch(f"{_PIPELINE}.sync_uploaded_files_to_workspace", new=AsyncMock(side_effect=OSError("disk full"))),
            caplog.at_level(logging.WARNING, logger=_PIPELINE),
        ):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert enriched.query == "read it"
        assert "Failed to sync uploaded files to workspace" in caplog.text

    async def test_archive_restore_actions_are_injected_and_their_results_reported(self, tmp_path: Path) -> None:
        archive_path = ".context/chat-enrich/compacted/result.txt"
        (tmp_path / archive_path).parent.mkdir(parents=True)
        (tmp_path / archive_path).write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
        request = _request(
            query="restore archived range",
            archive_restore_actions=[{"type": "archive_restore", "restore_arg": f"{archive_path}:2-3"}],
        )

        enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert enriched.query.startswith("restore archived range")
        assert "<archive_restore " in enriched.query
        assert "beta\ngamma" in enriched.query
        assert enriched.mention_warnings == []
        assert [(result["type"], result["outcome"]) for result in enriched.archive_restore_results] == [
            ("archive_restore_result", "restored")
        ]


class TestUrlReferences:
    @staticmethod
    def _request() -> AgentRequest:
        reference = MentionReferenceRequest(type="url", url="https://example.com/a", label="@url:https://example.com/a")
        return _request(query="summarize it", mention_references=[reference])

    async def test_the_reference_points_the_model_at_the_fetch_tool_by_default(self, tmp_path: Path) -> None:
        enriched = await enrich_query(self._request(), ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert enriched.query.startswith("summarize it")
        assert "https://example.com/a" in enriched.query
        assert "Read it with web_fetch_tool" in enriched.query

    async def test_the_reference_says_the_page_was_not_read_when_the_agent_cannot_fetch(self, tmp_path: Path) -> None:
        enriched = await enrich_query(
            self._request(), ChatContext(chat_workspace_dir=str(tmp_path)), None, web_fetch_enabled=False
        )

        assert isinstance(enriched.query, str)
        assert "https://example.com/a was not read" in enriched.query
        assert "Read it with web_fetch_tool" not in enriched.query


class TestStoredReferences:
    """A stored file reaches the model inline or through the workspace: a tool cannot read it from storage."""

    @staticmethod
    def _storage(files: dict[str, tuple[str, bytes]]) -> SimpleNamespace:
        metas = {
            file_id: SimpleNamespace(
                id=file_id,
                filename=name,
                size=len(content),
                content_type="text/plain",
                storage_path=f"uploads/{file_id}/{name}",
            )
            for file_id, (name, content) in files.items()
        }
        contents = {meta.storage_path: files[file_id][1] for file_id, meta in metas.items()}
        return SimpleNamespace(
            get_file_by_id=AsyncMock(side_effect=metas.get),
            get_file=AsyncMock(side_effect=metas.get),
            get_file_content_by_path=AsyncMock(side_effect=contents.get),
        )

    @staticmethod
    def _references(*file_ids: str) -> list[MentionReferenceRequest]:
        return [MentionReferenceRequest(type="uploaded_file", file_id=file_id, label=f"{file_id}.txt") for file_id in file_ids]

    async def test_a_file_over_the_per_file_limit_is_copied_into_the_workspace_and_listed(self, tmp_path: Path) -> None:
        content = b"line\n" * 30_000
        storage = self._storage({"big": ("big.txt", content)})
        request = _request(query="what is in it", mention_references=self._references("big"))

        with patch("app.core.storage.files_service", storage):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert "Content too large to inline" in enriched.query
        assert '<file name="big.txt" workspace_path="_uploaded/big.txt"/>' in enriched.query
        assert (tmp_path / "_uploaded" / "big.txt").read_bytes() == content

    async def test_a_small_file_the_total_budget_has_no_room_for_is_copied_and_listed(self, tmp_path: Path) -> None:
        full = {f"part{index}": (f"part{index}.txt", b"a" * 100 * 1024) for index in range(5)}
        storage = self._storage({**full, "late": ("late.txt", b"late file")})
        request = _request(query="what is in them", mention_references=self._references(*full, "late"))

        with patch("app.core.storage.files_service", storage):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert '<file name="late.txt" workspace_path="_uploaded/late.txt"/>' in enriched.query
        assert [path.name for path in (tmp_path / "_uploaded").iterdir()] == ["late.txt"]

    async def test_a_file_that_fits_stays_inline_and_is_not_copied(self, tmp_path: Path) -> None:
        storage = self._storage({"small": ("small.txt", b"inline body")})
        request = _request(query="what is in it", mention_references=self._references("small"))

        with patch("app.core.storage.files_service", storage):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert "inline body" in enriched.query
        assert "uploaded_files_in_workspace" not in enriched.query
        assert not (tmp_path / "_uploaded").exists()

    async def test_a_file_both_attached_and_referenced_is_copied_once(self, tmp_path: Path) -> None:
        content = b"line\n" * 30_000
        storage = self._storage({"big": ("big.txt", content)})
        request = _request(query="what is in it", mention_references=self._references("big"), uploaded_file_ids=["big", "big"])

        with patch("app.core.storage.files_service", storage):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert enriched.query.count("workspace_path=") == 1
        assert [path.name for path in (tmp_path / "_uploaded").iterdir()] == ["big.txt"]

    async def test_an_attachment_and_a_reference_the_block_could_not_carry_are_both_listed(self, tmp_path: Path) -> None:
        storage = self._storage({"big": ("big.txt", b"line\n" * 30_000), "sheet": ("sheet.csv", b"c" * 150 * 1024)})
        request = _request(query="compare", mention_references=self._references("big"), uploaded_file_ids=["sheet"])

        with patch("app.core.storage.files_service", storage):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert enriched.query.index('workspace_path="_uploaded/big.txt"') < enriched.query.index(
            'workspace_path="_uploaded/sheet.csv"'
        )

    async def test_a_file_the_copy_budget_has_no_room_for_is_named_as_having_no_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(upload_sync, "_MAX_SYNC_TOTAL_BYTES", 1024)
        storage = self._storage({"big": ("big.txt", b"line\n" * 30_000)})
        request = _request(query="what is in it", mention_references=self._references("big"))

        with patch("app.core.storage.files_service", storage):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert "Content too large to inline" in enriched.query
        assert '<file name="big.txt" reason="over_sync_budget"/>' in enriched.query
        assert "uploaded_files_in_workspace" not in enriched.query
        assert not (tmp_path / "_uploaded").exists()

    async def test_a_copy_that_fails_is_named_and_the_file_after_it_is_still_listed(self, tmp_path: Path) -> None:
        storage = self._storage({"big": ("big.txt", b"line\n" * 30_000), "sheet": ("sheet.csv", b"c" * 150 * 1024)})
        request = _request(query="compare", mention_references=self._references("big"), uploaded_file_ids=["sheet"])
        real_store_copy = upload_sync._store_copy

        def refuse_big(uploaded_dir: str, safe_name: str, content: bytes) -> tuple[str, bool]:
            if safe_name == "big.txt":
                raise OSError("disk full")
            return real_store_copy(uploaded_dir, safe_name, content)

        with (
            patch("app.core.storage.files_service", storage),
            patch(f"{_UPLOAD_SYNC}._store_copy", new=refuse_big),
        ):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert isinstance(enriched.query, str)
        assert '<file name="sheet.csv" workspace_path="_uploaded/sheet.csv"/>' in enriched.query
        assert '<file name="big.txt" reason="copy_failed"/>' in enriched.query
        assert enriched.query.index("<uploaded_files_in_workspace>") < enriched.query.index("<uploaded_files_not_in_workspace>")

    async def test_references_without_a_workspace_copy_nothing(self) -> None:
        storage = self._storage({"big": ("big.txt", b"line\n" * 30_000)})
        request = _request(query="what is in it", mention_references=self._references("big"))

        with patch("app.core.storage.files_service", storage):
            enriched = await enrich_query(request, ChatContext(), None)

        assert enriched.query == "what is in it"
        assert enriched.mention_warnings == [ContextReferenceWarning("workspace_unavailable")]
        storage.get_file.assert_not_called()


class TestParkedQuery:
    async def test_an_oversized_query_is_parked_in_the_workspace_and_the_turn_carries_the_stub(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        oversized = paste_over_the_limit()
        request = _request(query=[{"type": "text", "text": oversized}, dict(_IMAGE)])
        before = copy.deepcopy(request.query)

        with caplog.at_level(logging.INFO, logger=_PIPELINE):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert request.query == before
        assert isinstance(enriched.query, list)
        assert enriched.query[1:] == [_IMAGE]
        parked = _STUB_PATH.search(str(enriched.query[0]["text"]))
        assert parked is not None
        assert parked.group(1).startswith(f"{KEPT_SPILLOVER_DIR}/")
        assert (tmp_path / parked.group(1)).read_text(encoding="utf-8") == oversized
        assert "ContextBombGuard parked query for chat_id=chat-enrich" in caplog.text

    async def test_a_failing_sweep_of_stale_spill_files_does_not_fail_the_turn(self, tmp_path: Path) -> None:
        request = _request(query="read it")

        with patch.object(ContextBombDefenseService, "sweep_stale_spillover_files", side_effect=OSError("denied")):
            enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

        assert enriched.query == "read it"
