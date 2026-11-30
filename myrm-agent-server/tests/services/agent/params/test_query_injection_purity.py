"""Server-side context blocks are appended to a copy of the user query, never to the request's own.

[INPUT]
- app.services.agent.params.helpers / mention / enrichment (POS: query injectors under test)
- app.services.agent.params.models::AgentRequest (POS: request DTO whose query the stored draft shares)

[OUTPUT]
- Pins that every injector and the enrichment stage leave the query they were given untouched

[POS]
The stored first-turn draft of the user message holds `request.query` as its original input. An injector
that edited that list in place would write the mention and upload blocks into the persisted chat history.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services.agent.params.conversion.chat_context import ChatContext
from app.services.agent.params.enrichment import enrich_query
from app.services.agent.params.enrichment.archive_restore import inject_archive_restore_actions_into_query
from app.services.agent.params.enrichment.upload_sync import inject_uploaded_files_into_query
from app.services.agent.params.helpers import _append_text_to_query
from app.services.agent.params.mention import _inject_mentioned_files_into_query
from app.services.agent.params.models import AgentRequest, MentionReferenceRequest, MultimodalQuery

_IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}


def _query_with_text() -> list[dict[str, object]]:
    return [{"type": "text", "text": "look"}, copy.deepcopy(_IMAGE)]


def _query_without_text() -> list[dict[str, object]]:
    return [copy.deepcopy(_IMAGE)]


_INJECTORS: dict[str, Callable[[MultimodalQuery], MultimodalQuery]] = {
    "mention": lambda query: _inject_mentioned_files_into_query(query, "<mentioned_files/>"),
    "upload": lambda query: inject_uploaded_files_into_query(query, [("a.pdf", "_uploaded/a.pdf")]),
    "archive_restore": lambda query: inject_archive_restore_actions_into_query(query, "restored"),
}


class TestAppendTextToQuery:
    def test_a_string_query_joins_the_text_with_the_separator(self) -> None:
        assert _append_text_to_query("hi", "X") == "hiX"
        assert _append_text_to_query("hi", "X", separator="\n\n") == "hi\n\nX"

    def test_the_first_text_part_of_a_list_receives_the_text(self) -> None:
        query = _query_with_text()

        result = _append_text_to_query(query, "X", separator="\n\n")

        assert result == [{"type": "text", "text": "look\n\nX"}, _IMAGE]
        assert query == _query_with_text()
        assert result is not query
        assert result[0] is not query[0]

    def test_a_list_without_text_gains_a_part_of_its_own(self) -> None:
        query = _query_without_text()

        result = _append_text_to_query(query, "X", separator="\n\n")

        assert result == [_IMAGE, {"type": "text", "text": "X"}]
        assert query == _query_without_text()


@pytest.mark.parametrize("injector", _INJECTORS.values(), ids=_INJECTORS.keys())
@pytest.mark.parametrize("make_query", [_query_with_text, _query_without_text], ids=["with_text", "without_text"])
def test_an_injector_leaves_the_query_it_was_given_untouched(
    injector: Callable[[MultimodalQuery], MultimodalQuery],
    make_query: Callable[[], list[dict[str, object]]],
) -> None:
    query = make_query()

    result = injector(query)

    assert query == make_query()
    assert result != query


@pytest.mark.asyncio
async def test_enrichment_leaves_the_request_query_untouched(tmp_path: Path) -> None:
    (tmp_path / "note.txt").write_text("body", encoding="utf-8")
    request = AgentRequest(
        message_id="m1",
        query=_query_with_text(),
        uploaded_file_ids=["f1"],
        mention_references=[MentionReferenceRequest(type="workspace_file", path="note.txt", label="note.txt")],
    )
    before = copy.deepcopy(request.query)

    with patch(
        "app.services.agent.params.enrichment.pipeline.sync_uploaded_files_to_workspace",
        new=AsyncMock(return_value=[("a.pdf", "_uploaded/a.pdf")]),
    ):
        enriched = await enrich_query(request, ChatContext(chat_workspace_dir=str(tmp_path)), None)

    assert request.query == before
    assert isinstance(enriched.query, list)
    text = str(enriched.query[0]["text"])
    assert "<mentioned_files>" in text
    assert "<uploaded_files_in_workspace>" in text
