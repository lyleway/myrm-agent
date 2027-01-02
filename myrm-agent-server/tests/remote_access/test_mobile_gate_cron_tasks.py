"""Cron/Tasks scope of paired phones: exact operations, method boundaries, relay admission and host/revocation isolation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from app.config.settings import settings
from app.remote_access.mobile_gate import (
    is_mobile_cron_tasks_path,
    is_mobile_push_device_path,
    is_mobile_remote_api_path,
    mobile_path_method_allowed,
    pair_token_authorizes_path,
    require_remote_access_gate,
    resolve_pair_identity,
)
from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_WS_PURPOSE,
    create_pairing_token,
    parse_pairing_token,
    rotate_pairing_key,
)
from app.remote_access.relay.policy import admit
from app.remote_access.relay.protocol import OpenRequest

_SEALED = [("X-E2EE-Session", "session-1")]
_CRON_TASKS_OPERATIONS = [
    ("GET", "/api/v1/cron/"),
    ("GET", "/api/v1/tasks"),
    ("POST", "/api/v1/cron/job-1/trigger"),
    ("POST", "/api/v1/cron/job-1/pause"),
    ("POST", "/api/v1/cron/job-1/resume"),
    ("POST", "/api/v1/tasks/task-1/cancel"),
    ("POST", "/api/v1/tasks/task-1/retry"),
]
_CLOSED_PREFIX_PATHS = [
    "/api/v1/cron/blueprints",
    "/api/v1/cron/stats/usage",
    "/api/v1/cron/heartbeat/enable",
    "/api/v1/cron/job-1/duplicate",
    "/api/v1/cron/job-1/test-delivery",
    "/api/v1/cron/job-1/reset-baseline",
    "/api/v1/cron/job-1/runs",
    "/api/v1/cron/trigger/event",
    "/api/v1/tasks/stream",
    "/api/v1/tasks/test/seed-media-fixture",
    "/api/v1/tasks/task-1/unknown",
]


def _request(path: str, *, method: str = "GET", trust_zone: str = "remote_exposed", pair: str | None = None) -> SimpleNamespace:
    state = SimpleNamespace(trust_zone=trust_zone, e2ee_pair_token=pair, session_username=None)
    return SimpleNamespace(method=method, url=SimpleNamespace(path=path), state=state)


@pytest.mark.parametrize(("method", "path"), _CRON_TASKS_OPERATIONS)
def test_hub_list_token_authorizes_the_exact_cron_and_tasks_operations(method: str, path: str) -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    assert is_mobile_cron_tasks_path(path)
    assert is_mobile_remote_api_path(path)
    assert mobile_path_method_allowed(path, method)
    assert pair_token_authorizes_path(token, path, method)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/cron/"),
        ("DELETE", "/api/v1/cron/job-1"),
        ("PATCH", "/api/v1/cron/job-1"),
        ("GET", "/api/v1/cron/job-1"),
        ("GET", "/api/v1/cron/job-1/trigger"),
        ("POST", "/api/v1/tasks"),
        ("GET", "/api/v1/tasks/task-1/cancel"),
        ("DELETE", "/api/v1/tasks/task-1"),
    ],
)
def test_shared_paths_never_allow_the_wrong_method(method: str, path: str) -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    assert not pair_token_authorizes_path(token, path, method)


@pytest.mark.parametrize("path", _CLOSED_PREFIX_PATHS)
def test_cron_and_tasks_prefixes_stay_closed(path: str) -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    assert not is_mobile_remote_api_path(path)
    assert not is_mobile_cron_tasks_path(path)
    assert not pair_token_authorizes_path(token, path, "POST")


@pytest.mark.parametrize(("method", "path"), _CRON_TASKS_OPERATIONS)
@pytest.mark.parametrize(
    "purpose,chat_id",
    [
        (MOBILE_HUB_CONTROL_PURPOSE, "chat-1"),
        (BROWSER_TAKEOVER_PURPOSE, "chat-1"),
        (MOBILE_WS_PURPOSE, "chat-1"),
    ],
)
def test_chat_scoped_tokens_and_voice_tickets_never_reach_cron_or_tasks(
    purpose: str, chat_id: str, method: str, path: str
) -> None:
    token = create_pairing_token(chat_id=chat_id, purpose=purpose)

    assert not pair_token_authorizes_path(token, path, method)


def test_gate_refuses_unauthorized_requests_and_wrong_methods_on_a_remote_host() -> None:
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    control = create_pairing_token(chat_id="chat-1", purpose=MOBILE_HUB_CONTROL_PURPOSE)

    require_remote_access_gate(_request("/api/v1/cron/", method="GET", pair=hub))
    require_remote_access_gate(_request("/api/v1/tasks", method="GET", pair=hub))

    for request in (
        _request("/api/v1/cron/", method="GET"),
        _request("/api/v1/cron/", method="POST", pair=hub),
        _request("/api/v1/cron/job-1/trigger", method="GET", pair=hub),
        _request("/api/v1/cron/job-1/trigger", method="POST", pair=control),
        _request("/api/v1/tasks/task-1/cancel", method="POST"),
    ):
        with pytest.raises(HTTPException) as refused:
            require_remote_access_gate(request)
        assert refused.value.status_code == 401


def test_identity_resolution_also_checks_the_method() -> None:
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    control = create_pairing_token(chat_id="chat-1", purpose=MOBILE_HUB_CONTROL_PURPOSE)

    identity = resolve_pair_identity("/api/v1/cron/", hub, "GET")
    assert identity is not None and identity.bound_chat_id is None
    assert resolve_pair_identity("/api/v1/cron/", hub, "POST") is None
    assert resolve_pair_identity("/api/v1/tasks/task-1/cancel", hub, "POST") is not None
    assert resolve_pair_identity("/api/v1/tasks/task-1/cancel", control, "POST") is None


def test_a_token_from_another_host_does_not_authorize_cron_or_tasks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host_a = tmp_path / "host-a"
    host_b = tmp_path / "host-b"
    monkeypatch.setattr(settings.database, "state_dir", str(host_a))
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    assert pair_token_authorizes_path(token, "/api/v1/cron/", "GET")

    monkeypatch.setattr(settings.database, "state_dir", str(host_b))
    assert parse_pairing_token(token) is None
    assert not pair_token_authorizes_path(token, "/api/v1/cron/", "GET")
    assert resolve_pair_identity("/api/v1/cron/", token, "GET") is None
    with pytest.raises(HTTPException) as refused:
        require_remote_access_gate(_request("/api/v1/cron/", method="GET", pair=token))
    assert refused.value.status_code == 401

    monkeypatch.setattr(settings.database, "state_dir", str(host_a))
    assert pair_token_authorizes_path(token, "/api/v1/cron/", "GET")


def test_revoking_pairing_keys_invalidates_cron_and_tasks_access(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    assert pair_token_authorizes_path(token, "/api/v1/cron/job-1/trigger", "POST")

    rotate_pairing_key()

    assert not pair_token_authorizes_path(token, "/api/v1/cron/job-1/trigger", "POST")
    assert not pair_token_authorizes_path(token, "/api/v1/tasks", "GET")
    with pytest.raises(HTTPException) as refused:
        require_remote_access_gate(_request("/api/v1/cron/job-1/trigger", method="POST", pair=token))
    assert refused.value.status_code == 401


@pytest.mark.parametrize(
    ("method", "target"),
    [
        *_CRON_TASKS_OPERATIONS,
        ("POST", "/api/v1/remote-access/mobile/push/register"),
        ("POST", "/api/v1/remote-access/mobile/push/unregister"),
    ],
)
def test_relay_admits_exact_cron_tasks_and_push_operations_only_sealed(method: str, target: str) -> None:
    assert admit(OpenRequest(method, target, _SEALED, "203.0.113.9")) is None
    unsealed = OpenRequest(method, target, [], "203.0.113.9")
    assert admit(unsealed) == "API calls through the relay must be end-to-end encrypted"


@pytest.mark.parametrize(
    ("method", "target"),
    [
        ("POST", "/api/v1/cron/"),
        ("GET", "/api/v1/cron/job-1/trigger"),
        ("POST", "/api/v1/tasks"),
        ("GET", "/api/v1/tasks/task-1/cancel"),
        ("DELETE", "/api/v1/tasks/task-1/retry"),
        ("GET", "/api/v1/remote-access/mobile/push/register"),
        ("GET", "/api/v1/remote-access/mobile/push/unregister"),
    ],
)
def test_relay_refuses_the_wrong_method_for_restricted_paths(method: str, target: str) -> None:
    assert admit(OpenRequest(method, target, _SEALED, "203.0.113.9")) == "Method not allowed"


@pytest.mark.parametrize(
    "target",
    [*_CLOSED_PREFIX_PATHS, "/api/v1/cron/job-1"],
)
def test_relay_never_forwards_other_cron_or_tasks_paths(target: str) -> None:
    for method in ("GET", "POST", "PATCH", "DELETE"):
        assert admit(OpenRequest(method, target, _SEALED, "203.0.113.9")) == "Path is not available through the relay"


def test_push_device_path_constants_are_exact() -> None:
    assert is_mobile_push_device_path("/api/v1/remote-access/mobile/push/register")
    assert is_mobile_push_device_path("/api/v1/remote-access/mobile/push/unregister")
    assert not is_mobile_push_device_path("/api/v1/remote-access/mobile/push/other")
    assert not is_mobile_remote_api_path("/api/v1/remote-access/mobile/push/other")
    assert admit(OpenRequest("POST", "/api/v1/remote-access/mobile/push/other", _SEALED, "203.0.113.9")) == (
        "Path is not available through the relay"
    )


def test_dot_segments_cannot_pass_as_task_ids() -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    assert not is_mobile_remote_api_path("/api/v1/tasks/../cancel")
    assert not pair_token_authorizes_path(token, "/api/v1/tasks/../cancel", "POST")
    assert not pair_token_authorizes_path(token, "/api/v1/tasks/./retry", "POST")


def _routes_app(server_app) -> TestClient:
    @server_app.get("/api/v1/cron/")
    async def cron_list(request: Request) -> dict[str, bool]:
        require_remote_access_gate(request)
        return {"ok": True}

    @server_app.post("/api/v1/cron/{job_id}/trigger")
    async def cron_trigger(job_id: str, request: Request) -> dict[str, bool]:
        require_remote_access_gate(request)
        return {"triggered": bool(job_id)}

    return TestClient(server_app, client=("127.0.0.1", 50000))


def test_a_sealed_phone_reaches_cron_through_the_relay_only_with_its_hub_token(server_app) -> None:
    from tests.support.sealed_phone import SealedPhone

    with _routes_app(server_app) as client:
        phone = SealedPhone(client, via="relay")
        hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
        control = create_pairing_token(chat_id="chat-1", purpose=MOBILE_HUB_CONTROL_PURPOSE)

        assert phone.call("GET", "/api/v1/cron/", hub) == (200, {"ok": True})
        assert phone.call("POST", "/api/v1/cron/job-1/trigger", hub) == (200, {"triggered": True})
        assert phone.call("GET", "/api/v1/cron/", control)[0] == 401
        assert phone.call("GET", "/api/v1/cron/")[0] == 401
