"""The branches of the enrichment stage: what it appends, what it skips and what a failing step costs.

[INPUT]
- app.services.agent.params.enrichment::enrich_query (POS: enrichment stage under test)
- app.services.agent.params.models::AgentRequest, MentionReferenceRequest (POS: request DTO and its references)
- app.services.agent.params.reference_warnings::ContextReferenceWarning (POS: user-facing notice of a turn's @ references)
- tests.support.oversized_paste (POS: text sized from the limit that parks it)

[OUTPUT]
- Pins that the stage announces @-mentioned agents in a copy of the query, reports the references it skipped, tells an
  @url reference whether the turn's agent can fetch it, parks an oversized query and keeps the turn alive when a step
  that may fail (upload sync, agent lookup, sweep) does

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
from app.services.agent.params.enrichment import enrich_query
from app.services.agent.params.models import AgentRequest, MentionReferenceRequest
from app.services.agent.params.reference_warnings import ContextReferenceWarning
from app.services.chat.context_bomb_guard import ContextBombDefenseService
from tests.support.oversized_paste import paste_over_the_limit

_PIPELINE = "app.services.agent.params.enrichment.pipeline"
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
