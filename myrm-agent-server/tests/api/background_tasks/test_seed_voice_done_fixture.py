"""Integration tests for the seed-voice-done local fixture endpoint.

The fixture must publish the exact BACKGROUND_TASK_DONE payload that
WebuiVoiceWorkNotifier consumes to emit the voice_background_task_done
SYSTEM_NOTIFICATION over SSE. This guards the contract from the fixture side.
"""

from __future__ import annotations

from collections.abc import Iterator
from importlib import import_module
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def fixture_app() -> FastAPI:
    app = FastAPI()
    module = import_module("app.api.background_tasks.test_seed_voice_done")
    app.include_router(module.router, prefix="/api/v1/background-tasks")
    return app


@pytest.fixture
def client(init_test_database: None, fixture_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(fixture_app) as test_client:
        yield test_client


def test_seed_endpoint_publishes_voice_background_done(client: TestClient) -> None:
    """The fixture must publish the exact event WebuiVoiceWorkNotifier consumes."""
    from app.services.event.app_event_bus import AppEventType, get_event_bus

    bus = get_event_bus()
    queue = bus.subscribe()
    try:
        with patch("app.api.background_tasks.test_seed_voice_done.is_local_mode", return_value=True):
            resp = client.post("/api/v1/background-tasks/test/seed-voice-done")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        chat_id = str(body["chat_id"])
        task_id = str(body["task_id"])
        assert chat_id.startswith("e2evoice")
        assert task_id.startswith("voice-e2e")

        found: dict[str, object] | None = None
        for _ in range(100):
            event = queue.get_nowait()
            if event.event_type == AppEventType.BACKGROUND_TASK_DONE:
                found = dict(event.data)
                break
        assert found is not None, "no BACKGROUND_TASK_DONE event published"
        assert found["background_source"] == "voice"
        assert found["source_chat_id"] == chat_id
        assert found["chat_id"] == chat_id
        assert found["task_id"] == task_id
        assert found["status"] == "completed"
        assert found["title"]
    finally:
        bus.unsubscribe(queue)


def test_seed_endpoint_tells_a_task_that_goes_on_once_per_outcome(client: TestClient) -> None:
    """`blocked_first` publishes the blocked outcome and then the completed one, both for the same task."""
    from app.services.event.app_event_bus import AppEventType, get_event_bus
    from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON

    bus = get_event_bus()
    queue = bus.subscribe()
    try:
        with patch("app.api.background_tasks.test_seed_voice_done.is_local_mode", return_value=True):
            resp = client.post("/api/v1/background-tasks/test/seed-voice-done", params={"blocked_first": "true"})
        assert resp.status_code == 200, resp.text
        task_id = str(resp.json()["task_id"])

        told: list[tuple[str, str, str]] = []
        while not queue.empty():
            event = queue.get_nowait()
            if event.event_type == AppEventType.BACKGROUND_TASK_DONE:
                told.append((str(event.data["status"]), str(event.data["task_id"]), str(event.data["result"])))
        assert told == [
            ("blocked", task_id, APPROVAL_NEEDED_BLOCK_REASON),
            ("completed", task_id, "E2E voice background task result"),
        ]
    finally:
        bus.unsubscribe(queue)
