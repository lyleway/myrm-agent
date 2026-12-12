"""Shared HTTP clients for the goals router tests."""

from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from myrm_agent_harness.toolkits.storage.local import LocalStorageBackend

ControlCall = Callable[..., Response]


@pytest.fixture
def goal_stream_trigger() -> Iterator[AsyncMock]:
    """The unattended goal stream a resume starts: replaced so no test launches a real agent turn."""
    with patch(
        "app.services.agent.goals.goal_controls.trigger_goal_stream_with_failure_policy",
        new=AsyncMock(return_value=True),
    ) as trigger:
        yield trigger


@pytest.fixture
def client(tmp_path: Path, goal_stream_trigger: AsyncMock) -> Iterator[TestClient]:
    """A bare app that mounts only the goals router, backed by throwaway local storage."""
    from app.api.goals.router import router as goals_router

    app = FastAPI()
    app.include_router(goals_router, prefix="/api/v1")

    with (
        patch("app.platform_utils.get_storage_provider", return_value=LocalStorageBackend(str(tmp_path))),
        patch("app.api.goals.router.get_features") as mock_features,
    ):
        mock_features.return_value.get_bool.return_value = True
        with TestClient(app) as test_client:
            yield test_client


@pytest.fixture
async def api(tmp_path: Path, goal_stream_trigger: AsyncMock) -> AsyncIterator[httpx.AsyncClient]:
    """The goals router served in the test's own event loop, so requests can overlap and share a loop with a running turn."""
    from app.api.goals.router import router as goals_router

    app = FastAPI()
    app.include_router(goals_router, prefix="/api/v1")
    with (
        patch("app.platform_utils.get_storage_provider", return_value=LocalStorageBackend(str(tmp_path))),
        patch("app.api.goals.router.get_features") as features,
    ):
        features.return_value.get_bool.return_value = True
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client


@pytest.fixture
def control(client: TestClient) -> ControlCall:
    """POST a control for a goal: `control(session_id, goal_id, "pause", note="...")`."""

    def post(session_id: str, goal_id: str, action: str, **fields: object) -> Response:
        return client.post(f"/api/v1/goals/{session_id}/status", json={"action": action, "goal_id": goal_id, **fields})

    return post
