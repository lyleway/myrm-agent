"""A folder named with a line break takes nothing out of the protection checks it sits under (PTC repair roadmap D7).

The seven protection predicates used to answer ``False`` for any text holding a line break, so a workspace, a
batch directory or a mentioned file whose folder is named like that lost its credential and system-folder
checks. These tests drive the remaining consumers with such a path; the Files API consumers are in
``tests/api/files/test_shaped_name_guards.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.channels.core.outbound_attachment_guard import withhold_sensitive_attachments
from app.channels.types import MediaAttachment, MediaType
from app.services.agent.params.mention.context import MentionContext
from app.services.agent.params.mention.references.folder import workspace_folder_part
from app.services.agent.params.mention.references.workspace_file import _workspace_file_part
from app.services.agent.params.models import MentionReferenceRequest
from app.services.batch_directory._helpers import _resolve_directory
from app.services.workspace.workspace_path_policy import (
    WorkspacePathIssue,
    WorkspacePathValidationError,
    resolve_workspace_path,
)
from tests.channels.core.outbound_testkit import make_msg

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows file names cannot hold a line break")

SHAPED = "a\nb"


def _folder_with_files(tmp_path: Path, *names: str) -> Path:
    folder = tmp_path / SHAPED
    folder.mkdir()
    for name in names:
        (folder / name).write_text("API_KEY=sk-live-123" if name == ".env" else "meeting notes")
    return folder


def test_a_workspace_below_a_dangerous_root_is_refused_by_its_name() -> None:
    with pytest.raises(WorkspacePathValidationError) as refused:
        resolve_workspace_path(f"/etc/{SHAPED}")

    assert refused.value.issue is WorkspacePathIssue.DANGEROUS


def test_a_batch_directory_below_a_dangerous_root_is_refused_by_its_name() -> None:
    with pytest.raises(ValueError, match="Access denied"):
        _resolve_directory(f"/etc/{SHAPED}")


def test_an_attachment_in_the_folder_is_withheld_when_it_is_a_credential_file(tmp_path: Path) -> None:
    folder = _folder_with_files(tmp_path, ".env", "notes.txt")
    media = tuple(MediaAttachment(media_type=MediaType.DOCUMENT, path=str(folder / name)) for name in (".env", "notes.txt"))

    result = withhold_sensitive_attachments(make_msg("Here are the files", media=media))

    assert [m.display_name for m in result.media] == ["notes.txt"]


def test_a_mentioned_file_in_the_folder_is_refused_when_it_is_a_credential_file(tmp_path: Path) -> None:
    folder = _folder_with_files(tmp_path, ".env", "notes.txt")

    secret, _ = _workspace_file_part(str(folder / ".env"), ".env", None, None, 0)
    notes, _ = _workspace_file_part(str(folder / "notes.txt"), "notes.txt", None, None, 0)

    assert "access denied" in secret
    assert "sk-live-123" not in secret
    assert "meeting notes" in notes


@pytest.mark.anyio
async def test_a_mentioned_folder_below_a_dangerous_root_is_refused_by_its_name() -> None:
    context = MentionContext(workspace_real=f"/etc/{SHAPED}")

    await workspace_folder_part(MentionReferenceRequest(type="workspace_folder", path=".", label="@folder:."), context)

    assert len(context.parts) == 1
    assert "access denied" in context.parts[0]
