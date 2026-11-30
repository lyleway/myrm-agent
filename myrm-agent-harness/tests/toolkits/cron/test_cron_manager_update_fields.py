"""``CronManager.update_job`` stores each patch field it applies and honours the ``clear_*`` flags beside them."""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest

from myrm_agent_harness.toolkits.cron.triggers import TriggerConfig, WebhookTrigger
from myrm_agent_harness.toolkits.cron.types import CronJobPatch, DeliveryConfig
from tests.support.cron_manager_mocks import make_job, make_manager

# A patch is built by field name; a ``**dict[str, object]`` expansion would be checked against every field type.
_new_patch: Callable[..., CronJobPatch] = CronJobPatch

_WEBHOOK = DeliveryConfig(channel="webhook", target="https://example.invalid/hook")
_CRITERIA = ({"type": "contains", "value": "ok"},)
_TEMPLATE = {"workflow_template_id": "wf-1", "workflow_template_args": {"city": "Paris"}}
_LIMITS = {"max_retries": 3, "retry_backoff_ms": 500, "timeout_seconds": 90, "misfire_grace_seconds": 45}

# (stored job overrides, patch fields, the job fields that must hold these values afterwards)
_FIELD_CASES = [
    pytest.param({}, {"project_id": "proj-1"}, {"project_id": "proj-1"}, id="set-project"),
    pytest.param({"project_id": "proj-1"}, {"clear_project_id": True}, {"project_id": None}, id="clear-project"),
    pytest.param({}, _TEMPLATE, _TEMPLATE, id="set-workflow-template"),
    pytest.param(
        _TEMPLATE,
        {"clear_workflow_template": True},
        {"workflow_template_id": None, "workflow_template_args": None},
        id="clear-workflow-template",
    ),
    pytest.param({}, {"delivery": _WEBHOOK}, {"delivery": _WEBHOOK}, id="set-delivery"),
    pytest.param({}, {"allowed_roots": ("/data/reports",)}, {"allowed_roots": ("/data/reports",)}, id="set-roots"),
    pytest.param(
        {"tools_allowed": ("web_search",)}, {"clear_tools_allowed": True}, {"tools_allowed": None}, id="clear-tools"
    ),
    pytest.param({"skill_ids": ("skill-1",)}, {"clear_skill_ids": True}, {"skill_ids": ()}, id="clear-skills"),
    pytest.param({}, _LIMITS, _LIMITS, id="set-retry-and-time-limits"),
    pytest.param(
        {"pre_condition_script": "echo old"},
        {"pre_condition_script": "echo new"},
        {"pre_condition_script": "echo new"},
        id="replace-pre-condition-script",
    ),
    pytest.param({}, {"acceptance_criteria": _CRITERIA}, {"acceptance_criteria": _CRITERIA}, id="set-criteria"),
    pytest.param(
        {"acceptance_criteria": _CRITERIA},
        {"clear_acceptance_criteria": True},
        {"acceptance_criteria": ()},
        id="clear-criteria",
    ),
    pytest.param(
        {"triggers": TriggerConfig(webhooks=(WebhookTrigger(path="p", secret="s"),))},
        {"clear_triggers": True},
        {"triggers": None},
        id="clear-triggers",
    ),
]


@pytest.mark.parametrize(("stored", "patch_fields", "expected"), _FIELD_CASES)
async def test_update_applies_the_patch_field(
    stored: dict[str, object], patch_fields: dict[str, object], expected: dict[str, object]
) -> None:
    mgr = make_manager()
    job = make_job(**stored)
    mgr._store.get_job = AsyncMock(return_value=job)

    result = await mgr.update_job(job.id, _new_patch(**patch_fields))

    assert result is not None
    for field, value in expected.items():
        assert getattr(result, field) == value, field


async def test_a_webhook_trigger_added_by_an_update_gets_a_path_and_a_secret() -> None:
    mgr = make_manager()
    job = make_job()
    mgr._store.get_job = AsyncMock(return_value=job)

    result = await mgr.update_job(job.id, CronJobPatch(triggers=TriggerConfig(webhooks=(WebhookTrigger(),))))

    assert result is not None
    assert result.triggers is not None
    (webhook,) = result.triggers.webhooks
    assert webhook.path
    assert webhook.secret
