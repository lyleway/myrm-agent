"""Real Cron/Tasks routes under paired-phone tokens: strict summary whitelists and full desktop/WebUI responses.

The real cron and tasks routers run behind the server's own middleware chain; only their data sources (a scripted Cron
manager and TaskStore) are replaced with real domain objects carrying fictional sensitive values. SealedPhone drives the
relay path with a hub-list pair token, while loopback and a WebUI session prove desktop behavior did not regress.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.cron.triggers import TriggerConfig, WebhookTrigger
from myrm_agent_harness.toolkits.cron.types import (
    CronJob,
    DeliveryConfig,
    FailureAlertConfig,
    JobStatus,
    JobType,
    PauseReason,
    RunStatus,
    Schedule,
    ScheduleKind,
)
from myrm_agent_harness.toolkits.tasks import ErrorRecoverability, Task, TaskError, TaskStatus

from app.api.cron.routes import helpers
from app.api.cron.routes import router as cron_router
from app.api.tasks.deps import get_task_store
from app.api.tasks.router import router as tasks_router
from app.remote_access.pairing import (
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
    create_pairing_token,
    rotate_pairing_key,
)
from app.services.webui.session import SESSION_COOKIE_NAME, create_session_value
from tests.support.sealed_phone import TUNNEL_HOST, SealedPhone

_NOW = datetime(2027, 1, 2, 8, 0, tzinfo=UTC)
_CRON_ID = "job-mobile-1"
_TASK_ID = "task-mobile-1"

_CRON_SUMMARY_FIELDS = frozenset(
    {
        "id",
        "name",
        "job_type",
        "status",
        "schedule",
        "next_run_at",
        "last_run_at",
        "last_status",
        "last_error",
        "consecutive_failures",
        "paused_reason",
        "created_at",
        "updated_at",
    }
)
_CRON_LIST_FIELDS = frozenset({"items", "total", "offset", "limit", "has_more"})
_CRON_FORBIDDEN_KEYS = frozenset(
    {
        "delivery",
        "failure_delivery",
        "failure_alert",
        "triggers",
        "prompt",
        "command",
        "pre_condition_script",
        "allowed_roots",
        "monitor_config",
        "workflow_template_id",
        "workflow_template_args",
        "workflow_template_display_name",
        "active_hours",
        "required_capabilities",
        "tools_allowed",
        "skill_ids",
        "context_from",
        "acceptance_criteria",
        "model",
        "chat_id",
        "agent_id",
        "project_id",
        "secret",
    }
)
_TASK_SUMMARY_FIELDS = frozenset({"task_id", "task_type", "status", "priority", "progress", "created_at", "updated_at"})
_TASK_FORBIDDEN_KEYS = frozenset({"payload", "result", "error", "progress_message", "started_at", "completed_at", "traceback"})
_CRON_SECRETS = (
    "SECRET_CRON_DELIVERY_SECRET",
    "SECRET_CRON_FAILURE_DELIVERY_SECRET",
    "SECRET_CRON_ALERT_DELIVERY_SECRET",
    "SECRET_CRON_WEBHOOK_PATH",
    "SECRET_CRON_WEBHOOK_SECRET",
    "SECRET_CRON_PROMPT_VALUE",
    "SECRET_CRON_COMMAND_VALUE",
    "SECRET_CRON_PRECONDITION_SCRIPT",
    "/srv/secret-workspace-root",
)
_TASK_SECRETS = (
    "SECRET_TASK_PAYLOAD_VALUE",
    "SECRET_TASK_RESULT_VALUE",
    "SECRET_TASK_ERROR_VALUE",
    "SECRET_TASK_PROGRESS_VALUE",
)


def _as_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def _as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast("list[object]", value)


def _all_keys(value: object) -> set[str]:
    if isinstance(value, list):
        keys: set[str] = set()
        for item in value:
            keys |= _all_keys(item)
        return keys
    if not isinstance(value, dict):
        return set()
    mapping = cast("dict[object, object]", value)
    keys = {str(key) for key in mapping}
    for child in mapping.values():
        keys |= _all_keys(child)
    return keys


def _fictional_cron_job() -> CronJob:
    return CronJob(
        id=_CRON_ID,
        name="Fictional scheduled report",
        job_type=JobType.AGENT,
        status=JobStatus.PAUSED,
        schedule=Schedule(kind=ScheduleKind.CRON, expr="0 8 * * *", tz="Asia/Shanghai"),
        prompt="SECRET_CRON_PROMPT_VALUE",
        model="fictional-model",
        chat_id="chat-fixture",
        agent_id="agent-fixture",
        project_id="project-fixture",
        command="SECRET_CRON_COMMAND_VALUE",
        allowed_roots=("/srv/secret-workspace-root",),
        pre_condition_script="SECRET_CRON_PRECONDITION_SCRIPT",
        delivery=DeliveryConfig(
            channel="webhook",
            target="https://hooks.example.test/delivery",
            secret="SECRET_CRON_DELIVERY_SECRET",
        ),
        failure_delivery=DeliveryConfig(
            channel="webhook",
            target="https://hooks.example.test/failure",
            secret="SECRET_CRON_FAILURE_DELIVERY_SECRET",
        ),
        failure_alert=FailureAlertConfig(
            enabled=True,
            after=2,
            cooldown_seconds=60,
            delivery=DeliveryConfig(
                channel="webhook",
                target="https://hooks.example.test/alert",
                secret="SECRET_CRON_ALERT_DELIVERY_SECRET",
            ),
        ),
        triggers=TriggerConfig(
            webhooks=(
                WebhookTrigger(
                    path="SECRET_CRON_WEBHOOK_PATH",
                    secret="SECRET_CRON_WEBHOOK_SECRET",
                ),
            )
        ),
        next_run_at=_NOW + timedelta(minutes=5),
        last_run_at=_NOW - timedelta(minutes=5),
        last_status=RunStatus.ERROR,
        last_error="fictional-run-error",
        consecutive_failures=2,
        paused_reason=PauseReason.SCHEDULE_ERROR,
        created_at=_NOW - timedelta(days=1),
        updated_at=_NOW,
    )


def _fictional_task() -> Task:
    return Task(
        task_id=_TASK_ID,
        task_type="image_generate",
        user_id="local-user",
        status=TaskStatus.FAILED,
        payload={"prompt": "SECRET_TASK_PAYLOAD_VALUE"},
        result={"markdown": "SECRET_TASK_RESULT_VALUE"},
        error=TaskError(
            error_type="fictional_error",
            message="SECRET_TASK_ERROR_VALUE",
            recoverable=ErrorRecoverability.TRANSIENT,
        ),
        progress=0.42,
        progress_message="SECRET_TASK_PROGRESS_VALUE",
        started_at=_NOW - timedelta(minutes=2),
        completed_at=_NOW - timedelta(minutes=1),
        created_at=_NOW - timedelta(minutes=3),
        updated_at=_NOW,
        priority=7,
    )


class _CronDataSource:
    """Scripted Cron manager returning the real CronJob domain object; only the data source is replaced."""

    def __init__(self, jobs: list[CronJob]) -> None:
        self.jobs = jobs

    async def list_jobs(
        self,
        *,
        name_filter: str | None = None,
        chat_id: str | None = None,
        project_id: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[CronJob]:
        del name_filter, chat_id, project_id
        start = offset or 0
        return self.jobs[start:] if limit is None else self.jobs[start : start + limit]

    async def count_jobs(self) -> int:
        return len(self.jobs)

    async def batch_get_monitor_states(self, job_ids: list[str]) -> dict[str, object]:
        del job_ids
        return {}

    async def pause_job(self, job_id: str) -> CronJob | None:
        return self._transition(job_id, JobStatus.PAUSED, keep_paused_reason=True)

    async def resume_job(self, job_id: str) -> CronJob | None:
        return self._transition(job_id, JobStatus.ACTIVE, keep_paused_reason=False)

    def _transition(self, job_id: str, status: JobStatus, *, keep_paused_reason: bool) -> CronJob | None:
        for index, job in enumerate(self.jobs):
            if job.id != job_id:
                continue
            updated = replace(job, status=status, paused_reason=job.paused_reason if keep_paused_reason else None)
            self.jobs[index] = updated
            return updated
        return None


class _TaskDataSource:
    def __init__(self, tasks: list[Task]) -> None:
        self.tasks = tasks

    async def list_tasks(self, filters: object) -> list[Task]:
        del filters
        return list(self.tasks)


@pytest.fixture
def mobile_app(server_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    server_app.include_router(cron_router, prefix="/api/v1/cron")
    server_app.include_router(tasks_router, prefix="/api/v1/tasks")
    manager = _CronDataSource([_fictional_cron_job()])
    store = _TaskDataSource([_fictional_task()])
    monkeypatch.setattr(helpers, "_get_manager", lambda: manager)

    async def _get_store() -> _TaskDataSource:
        return store

    server_app.dependency_overrides[get_task_store] = _get_store
    return server_app


def _client(app: FastAPI) -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8000")


def _assert_no_secrets(body: object, secrets: tuple[str, ...], forbidden_keys: frozenset[str]) -> None:
    serialized = json.dumps(body, ensure_ascii=False)
    assert not (_all_keys(body) & forbidden_keys)
    for secret in secrets:
        assert secret not in serialized


def test_pair_tokens_get_exact_cron_and_tasks_summary_shapes(mobile_app: FastAPI) -> None:
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    with _client(mobile_app) as client:
        phone = SealedPhone(client, via="relay")

        status, body = phone.call("GET", "/api/v1/cron/", hub)
        assert status == 200
        listed = _as_dict(body)
        assert set(listed) == _CRON_LIST_FIELDS
        assert listed["total"] == 1 and listed["offset"] == 0 and listed["limit"] == 50 and listed["has_more"] is False
        job_item = _as_dict(_as_list(listed["items"])[0])
        assert set(job_item) == _CRON_SUMMARY_FIELDS
        assert job_item["id"] == _CRON_ID
        assert job_item["name"] == "Fictional scheduled report"
        assert job_item["status"] == "paused"
        assert job_item["job_type"] == "agent"
        assert job_item["last_status"] == "error"
        assert job_item["last_error"] == "fictional-run-error"
        assert job_item["consecutive_failures"] == 2
        assert job_item["paused_reason"] == "schedule_error"
        assert _as_dict(job_item["schedule"])["expr"] == "0 8 * * *"
        _assert_no_secrets(listed, _CRON_SECRETS, _CRON_FORBIDDEN_KEYS)

        for action, expected_status in (("pause", "paused"), ("resume", "active")):
            status, body = phone.call("POST", f"/api/v1/cron/{_CRON_ID}/{action}", hub)
            assert status == 200
            changed = _as_dict(body)
            assert set(changed) == _CRON_SUMMARY_FIELDS
            assert changed["id"] == _CRON_ID
            assert changed["status"] == expected_status
            _assert_no_secrets(changed, _CRON_SECRETS, _CRON_FORBIDDEN_KEYS)

        status, body = phone.call("GET", "/api/v1/tasks?detail=true", hub)
        assert status == 200
        tasks_body = _as_dict(body)
        assert set(tasks_body) == {"tasks", "total"}
        assert tasks_body["total"] == 1
        task_item = _as_dict(_as_list(tasks_body["tasks"])[0])
        assert set(task_item) == _TASK_SUMMARY_FIELDS
        assert task_item["task_id"] == _TASK_ID
        assert task_item["task_type"] == "image_generate"
        assert task_item["status"] == "failed"
        assert task_item["priority"] == 7
        assert task_item["progress"] == 0.42
        _assert_no_secrets(tasks_body, _TASK_SECRETS, _TASK_FORBIDDEN_KEYS)


def test_missing_control_and_revoked_tokens_are_refused_on_real_routes(mobile_app: FastAPI) -> None:
    hub = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    control = create_pairing_token(chat_id="chat-fixture", purpose=MOBILE_HUB_CONTROL_PURPOSE)
    with _client(mobile_app) as client:
        phone = SealedPhone(client, via="relay")
        denied_calls = [
            ("GET", "/api/v1/cron/", None),
            ("GET", "/api/v1/cron/", control),
            ("POST", f"/api/v1/cron/{_CRON_ID}/pause", None),
            ("POST", f"/api/v1/cron/{_CRON_ID}/pause", control),
            ("POST", f"/api/v1/cron/{_CRON_ID}/resume", control),
            ("GET", "/api/v1/tasks?detail=true", None),
            ("GET", "/api/v1/tasks?detail=true", control),
        ]
        for method, path, token in denied_calls:
            status, _ = phone.call(method, path, token)
            assert status == 401, (method, path, token)

        assert phone.call("GET", "/api/v1/cron/", hub)[0] == 200
        rotate_pairing_key()
        assert phone.call("GET", "/api/v1/cron/", hub)[0] == 401
        assert phone.call("POST", f"/api/v1/cron/{_CRON_ID}/pause", hub)[0] == 401
        assert phone.call("GET", "/api/v1/tasks?detail=true", hub)[0] == 401


@pytest.mark.usefixtures("protected_webui")
def test_desktop_and_webui_sessions_keep_full_responses(mobile_app: FastAPI) -> None:
    cookie = create_session_value("admin")
    webui_headers = {**TUNNEL_HOST, "Cookie": f"{SESSION_COOKIE_NAME}={cookie}"}
    with _client(mobile_app) as client:
        for headers in ({}, webui_headers):
            response = client.get("/api/v1/cron/", headers=headers)
            assert response.status_code == 200
            listed = response.json()
            assert listed["total"] == 1
            job = listed["items"][0]
            assert job["prompt"] == "SECRET_CRON_PROMPT_VALUE"
            assert job["command"] == "SECRET_CRON_COMMAND_VALUE"
            assert job["pre_condition_script"] == "SECRET_CRON_PRECONDITION_SCRIPT"
            assert job["allowed_roots"] == ["/srv/secret-workspace-root"]
            assert job["delivery"]["secret"] == "SECRET_CRON_DELIVERY_SECRET"
            assert job["failure_delivery"]["secret"] == "SECRET_CRON_FAILURE_DELIVERY_SECRET"
            assert job["failure_alert"]["delivery"]["secret"] == "SECRET_CRON_ALERT_DELIVERY_SECRET"
            assert job["triggers"]["webhooks"][0]["path"] == "SECRET_CRON_WEBHOOK_PATH"
            assert job["triggers"]["webhooks"][0]["secret"] == "SECRET_CRON_WEBHOOK_SECRET"

            for action in ("pause", "resume"):
                changed = client.post(f"/api/v1/cron/{_CRON_ID}/{action}", headers=headers)
                assert changed.status_code == 200
                assert changed.json()["delivery"]["secret"] == "SECRET_CRON_DELIVERY_SECRET"
                assert changed.json()["triggers"]["webhooks"][0]["secret"] == "SECRET_CRON_WEBHOOK_SECRET"

            tasks = client.get("/api/v1/tasks?detail=true", headers=headers)
            assert tasks.status_code == 200
            task = tasks.json()["tasks"][0]
            assert task["payload"] == {"prompt": "SECRET_TASK_PAYLOAD_VALUE"}
            assert task["result"] == {"markdown": "SECRET_TASK_RESULT_VALUE"}
            assert task["error"]["message"] == "SECRET_TASK_ERROR_VALUE"
            assert task["progress_message"] == "SECRET_TASK_PROGRESS_VALUE"
            assert task["started_at"] is not None and task["completed_at"] is not None
