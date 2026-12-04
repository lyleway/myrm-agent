"""Real-model E2E: a stored upload the user references with @ is read by the model, inline or from the workspace.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model and ``mentionReferences`` of type ``uploaded_file`` (POS: the whole server
  path, real provider calls, the real file tools)
- A local storage under a temp directory behind ``app.core.storage.files_service`` (POS: the user's library of uploaded files)

[OUTPUT]
- test_a_file_over_the_per_file_limit_is_read_from_the_workspace: 165 KB of text the block cannot carry; the model finds the codeword
- test_a_file_the_total_budget_has_no_room_for_is_read_from_the_workspace: the sixth of six 95 KiB files; the model finds its codeword
- test_a_file_that_fits_is_answered_from_the_message_alone: no tool call and no workspace listing for a file that is inline
- test_a_file_the_copy_could_not_be_made_for_is_reported_as_unreadable: the copy budget has no room for the 165 KB file; the model is
  told the file has no workspace path and says CANNOT READ instead of guessing

[POS]
Server pytest-only, marker ``e2e`` (``-m e2e``). Proves what the unit tests cannot: that the model, told only that a referenced file was
too large to inline, finds the copy the server put in the workspace instead of giving up on a file it cannot see anywhere else, and that
it says so when the server could not make that copy.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.storage.local import LocalStorageBackend

from app.core.storage.service import FilesService
from app.services.agent.params.enrichment import upload_sync
from tests.api.agent.utils import check_e2e_errors, get_lite_model_selection
from tests.support.real_model_workspace_turns import new_chat, resume_request, stream_turn, turn_request
from tests.support.test_secrets import resolve_test_env

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.timeout(900),
    pytest.mark.skipif(not resolve_test_env("BASIC_API_KEY"), reason="E2E test requires BASIC_API_KEY environment variable"),
]

_APPROVAL_EVENT_TYPES = ("approval_required", "tool_approval_request")
_MAX_APPROVAL_ROUNDS = 10
_PER_FILE_LIMIT_FILE_BYTES = 165_860
_BUDGET_FILE_BYTES = 95 * 1024
_QUESTION = (
    "In the file {name} that I referenced with @, what is the release codeword? "
    "Answer with only the codeword. If you cannot read the file, say exactly: CANNOT READ."
)


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FilesService:
    """The user's library of uploaded files, kept under the test's temp directory."""
    service = FilesService(storage=LocalStorageBackend(tmp_path / "storage"))
    monkeypatch.setattr("app.core.storage.files_service", service)
    return service


def _text_with_codeword(codeword: str, size_bytes: int, codeword_line: int) -> bytes:
    """Numbered filler lines up to ``size_bytes``, with the codeword on one of them."""
    lines: list[str] = []
    size = 0
    number = 1
    while size < size_bytes:
        if number == codeword_line:
            line = f"{number:05d} The release codeword of this archive is {codeword}."
        else:
            line = f"{number:05d} routine entry {number}: nothing to report about shipment {number * 7919 % 10007}."
        lines.append(line)
        size += len(line) + 1
        number += 1
    assert number > codeword_line, "the file is too short to hold the codeword line"
    return "\n".join(lines).encode()


def _upload(library: FilesService, name: str, content: bytes) -> dict[str, str]:
    stored = asyncio.run(library.upload_file(name, content, "text/plain"))
    return {"type": "uploaded_file", "fileId": stored.id, "label": name}


def _turn(client: TestClient, question: str, references: list[dict[str, str]]) -> list[dict[str, object]]:
    """Run the turn to its end, approving every pending action the way the UI does."""
    request = turn_request(question, new_chat(client), get_lite_model_selection())
    request["mentionReferences"] = references
    latest = stream_turn(client, request)
    collected = list(latest)
    for _ in range(_MAX_APPROVAL_ROUNDS):
        if not any(event.get("type") in _APPROVAL_EVENT_TYPES for event in latest):
            break
        latest = stream_turn(client, resume_request(request))
        collected.extend(latest)
    check_e2e_errors(collected)
    return collected


def _answer(collected: Sequence[dict[str, object]]) -> str:
    return "".join(str(event.get("data", "")) for event in collected if event.get("type") == "message")


def _tool_names(collected: Sequence[dict[str, object]]) -> list[str]:
    return [str(event["tool_name"]) for event in collected if event.get("type") == "tasks_steps" and event.get("tool_name")]


def test_a_file_over_the_per_file_limit_is_read_from_the_workspace(client: TestClient, library: FilesService) -> None:
    content = _text_with_codeword("MOSSY-LANTERN-4471", _PER_FILE_LIMIT_FILE_BYTES, 1400)
    reference = _upload(library, "archive.txt", content)

    collected = _turn(client, _QUESTION.format(name="archive.txt"), [reference])

    assert "MOSSY-LANTERN-4471" in _answer(collected), _answer(collected)
    assert _tool_names(collected), "the codeword is on line 1400: the model has to read the file with a tool"


def test_a_file_the_total_budget_has_no_room_for_is_read_from_the_workspace(client: TestClient, library: FilesService) -> None:
    references: list[dict[str, str]] = []
    codewords: list[str] = []
    for index in range(1, 7):
        codeword = f"AMBER-{index}-{index * 7919 % 9973:04d}"
        codewords.append(codeword)
        references.append(_upload(library, f"part_{index}.txt", _text_with_codeword(codeword, _BUDGET_FILE_BYTES, 900)))

    collected = _turn(client, _QUESTION.format(name="part_6.txt"), references)

    assert codewords[5] in _answer(collected), _answer(collected)


def test_a_file_that_fits_is_answered_from_the_message_alone(
    client: TestClient, library: FilesService, sent: list[list[dict[str, object]]]
) -> None:
    reference = _upload(library, "notes_small.txt", _text_with_codeword("PLUM-HARBOR-2081", 20_000, 150))

    collected = _turn(client, _QUESTION.format(name="notes_small.txt"), [reference])

    assert "PLUM-HARBOR-2081" in _answer(collected), _answer(collected)
    assert _tool_names(collected) == []
    assert "uploaded_files_in_workspace" not in "\n".join(json.dumps(request, ensure_ascii=False) for request in sent)


def test_a_file_the_copy_could_not_be_made_for_is_reported_as_unreadable(
    client: TestClient, library: FilesService, sent: list[list[dict[str, object]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(upload_sync, "_MAX_SYNC_TOTAL_BYTES", 1024)
    codeword = "SILENT-HERON-5530"
    reference = _upload(library, "archive.txt", _text_with_codeword(codeword, _PER_FILE_LIMIT_FILE_BYTES, 1400))

    collected = _turn(client, _QUESTION.format(name="archive.txt"), [reference])

    answer = _answer(collected)
    assert "CANNOT READ" in answer, answer
    assert codeword not in answer
    requests = "\n".join(json.dumps(request, ensure_ascii=False) for request in sent)
    assert "uploaded_files_not_in_workspace" in requests
    assert "over_sync_budget" in requests
