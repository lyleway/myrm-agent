"""What the file-name search refuses: a workspace that is not a directory.

Mirrors `app.api.files.browse.search._search_workspace`. The search box of the Files tab can still hold a workspace whose
folder was deleted or replaced by a file; the refusal has to reach the caller from the scan's worker thread.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from fastapi import HTTPException

from app.api.files.browse.search import _search_workspace
from app.api.files.scan_slot import run_scan


@pytest.mark.parametrize("kind", ["deleted", "file"])
async def test_the_search_refuses_a_workspace_that_is_not_a_directory(tmp_path: Path, kind: str) -> None:
    target = tmp_path / "workspace"
    if kind == "file":
        target.write_text("not a directory")

    with pytest.raises(HTTPException) as refused:
        await run_scan(_search_workspace, str(target), "app", 10)

    assert refused.value.status_code == 400
    assert "Path is not a directory" in cast(dict[str, str], refused.value.detail)["message"]
