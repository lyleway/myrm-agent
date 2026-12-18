"""Fixtures of the Google Gemini Omni provider tests."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest

from tests.toolkits.llms.video.google_omni import docs
from tests.toolkits.llms.video.google_omni.support import DOWNLOAD_TARGET, ok, video_response

if TYPE_CHECKING:
    import respx


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    """Every request goes to a respx router that records it; a route need not be reached."""
    respx = pytest.importorskip("respx")
    with respx.mock(assert_all_called=False) as mock:
        yield mock


@pytest.fixture
def download() -> Iterator[AsyncMock]:
    """The SSRF-protected download, answered with the sample video; the mock records each download."""
    with patch(DOWNLOAD_TARGET, AsyncMock(return_value=video_response())) as mock:
        yield mock


@pytest.fixture
def created(router: respx.MockRouter) -> respx.Route:
    """The create call answers with the finished sample interaction and the sample file is ACTIVE."""
    router.get(docs.FILE_URL).mock(return_value=ok(docs.file_resource("ACTIVE")))
    return router.post(f"{docs.API_ROOT}/interactions").mock(return_value=ok(docs.completed_interaction()))
