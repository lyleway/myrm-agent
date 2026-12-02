"""A folder named with a line break takes nothing out of the Files guards (PTC repair roadmap D7).

POSIX allows a line break in a directory name, so ``<workspace>/a\\nb/id_rsa`` is a real file. The protection
predicates used to answer ``False`` for any text holding one, which left every guard below that reads them (file
preview, file tree, file search, workspace validation, artifact proxy, evicted output, organize) open for the files
inside such a folder. Each test here drives one consumer with a path of that shape and asserts the refusal the
single-line spelling already gets.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from app.api.files import workspace_ops
from app.api.files.browse.listing import _scan_tree
from app.api.files.browse.search import _search_files
from app.api.files.evicted import _resolve_evicted_path
from app.services.files.organize import apply as organize_apply
from app.services.files.organize import validation as organize_validation
from tests.support.minimal_app import build_minimal_app

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows file names cannot hold a line break")

SHAPED = "a\nb"
EVICTED_FILE = "output_0123abcd.txt"


def _message_of(refused: HTTPException) -> str:
    return cast(dict[str, str], refused.detail)["message"]


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A workspace whose folder ``a\\nb`` holds a credential file next to an ordinary one."""
    shaped = tmp_path / SHAPED
    shaped.mkdir()
    (shaped / "id_rsa").write_text("-----BEGIN OPENSSH PRIVATE KEY-----")
    (shaped / "notes.txt").write_text("meeting notes")
    return tmp_path


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=build_minimal_app(preset="files"))  # type: ignore[arg-type]
    async with AsyncClient(transport=transport, base_url="http://test") as session:
        yield session


@pytest.mark.anyio
async def test_the_preview_refuses_a_credential_file_below_the_folder(client: AsyncClient, workspace: Path) -> None:
    refused = await client.get("/api/v1/files/browse/content", params={"path": f"{SHAPED}/id_rsa", "workspace": str(workspace)})
    served = await client.get("/api/v1/files/browse/content", params={"path": f"{SHAPED}/notes.txt", "workspace": str(workspace)})

    assert refused.status_code == 400
    assert "sensitive file" in refused.text
    assert served.status_code == 200


def test_the_tree_leaves_out_a_credential_file_below_the_folder(workspace: Path) -> None:
    boundary = os.path.realpath(workspace)

    entries = _scan_tree(boundary, boundary, 1, 2, [0], 10_000)

    names = {child.name for entry in entries for child in entry.children or []}
    assert names == {"notes.txt"}


def test_the_search_leaves_out_a_credential_file_below_the_folder(workspace: Path) -> None:
    found = {result.name for result in _search_files(os.path.realpath(workspace), "", 10)}

    assert found == {"notes.txt"}


def test_workspace_validation_refuses_a_credential_file_below_the_folder(workspace: Path) -> None:
    with pytest.raises(HTTPException) as refused:
        workspace_ops.validate_target(str(workspace / SHAPED / "id_rsa"), str(workspace))

    assert _message_of(refused.value) == "Access denied: sensitive file"
    assert workspace_ops.validate_target(str(workspace / SHAPED / "notes.txt"), str(workspace))


@pytest.mark.parametrize(
    "resolve",
    [workspace_ops.resolve_workspace, organize_apply._resolve_workspace, organize_validation._resolve_workspace],
    ids=["workspace_ops", "organize_apply", "organize_validation"],
)
def test_a_workspace_below_a_dangerous_root_is_refused_by_its_name(resolve: Callable[[str], str]) -> None:
    with pytest.raises(HTTPException) as refused:
        resolve(f"/etc/{SHAPED}")

    assert _message_of(refused.value) == f"Access denied for workspace: /etc/{SHAPED}"


def test_the_artifact_proxy_refuses_a_dangerous_path_by_its_name(workspace: Path) -> None:
    client = TestClient(build_minimal_app("vault_proxy"))

    with patch("app.api.files.vault_proxy.is_local_mode", return_value=True):
        response = client.get(
            "/api/v1/files/vault/render", params={"filepath": f"/etc/{SHAPED}.png", "workspace": str(workspace)}
        )

    assert response.status_code == 403
    assert response.json()["detail"] == "Access denied: Dangerous path detected"


@pytest.mark.anyio
async def test_an_evicted_output_below_a_dangerous_root_is_refused_by_its_name() -> None:
    with (
        patch("app.api.files.evicted._get_evicted_workspace_root", new=AsyncMock(return_value=f"/etc/{SHAPED}")),
        pytest.raises(HTTPException) as refused,
    ):
        await _resolve_evicted_path("chat1", EVICTED_FILE)

    assert refused.value.status_code == 403
    assert refused.value.detail == "Access denied"
