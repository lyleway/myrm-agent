"""Cron job CRUD REST endpoints.

Thin delegation layer: parameter parsing → CronManager → response conversion.

[INPUT]
- cron.routes.helpers (POS: conversion utilities and manager accessor)
- cron.schemas (POS: request/response Pydantic models)
- remote_access.mobile_gate::admitted_by_pair_token (POS: whether the request was admitted on a pair token)
- services.risk.refusal::reject_if_risky (POS: refuses a job prompt a risk rule holds)
- cron.routes.helpers::_check_allowed_roots (POS: allowed roots pass the workspace path gate before they are stored)

[OUTPUT]
- GET /  — list jobs (paginated); paired phones receive only the MobileCronJobsListResponse summary whitelist
- POST / — create job
- GET /{job_id} — get single job
- PATCH /{job_id} — update job
- DELETE /{job_id} — delete job

[POS]
Cron job CRUD REST endpoints. Lifecycle action endpoints (duplicate, pause, resume, trigger,
test-delivery, reset-baseline) are located in `actions.py`. The paired-phone list branch returns the whitelist JSON
directly instead of passing through CronJobResponse, so sensitive delivery/trigger/prompt fields never serialize.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from myrm_agent_harness.toolkits.cron.types import DeliveryConfig, FailureAlertConfig

from app.api.cron.schemas import (
    CronJobCreate,
    CronJobResponse,
    CronJobsListResponse,
    CronJobUpdate,
    MobileCronJobsListResponse,
)
from app.core.cron.adapters.tools_policy import normalize_cron_tools_allowed
from app.core.infra.ingress_requirement import invalidate_ingress_requirement_cache
from app.remote_access.mobile_gate import admitted_by_pair_token
from app.services.risk.refusal import reject_if_risky

from . import helpers as _h

router = APIRouter()


@router.get("/", response_model=CronJobsListResponse)
async def list_jobs(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    search: str | None = Query(None, max_length=200),
    chat_id: str | None = Query(None, max_length=255),
    project_id: str | None = Query(None, max_length=255),
) -> CronJobsListResponse | JSONResponse:
    mgr = _h._get_manager()

    name_filter = search.strip() if search else None
    chat_filter = chat_id.strip() if chat_id else None
    project_filter = project_id.strip() if project_id else None
    jobs = await mgr.list_jobs(
        name_filter=name_filter,
        chat_id=chat_filter,
        project_id=project_filter,
        limit=limit,
        offset=offset,
    )
    if name_filter or chat_filter or project_filter:
        all_matched = await mgr.list_jobs(
            name_filter=name_filter,
            chat_id=chat_filter,
            project_id=project_filter,
        )
        total = len(all_matched)
    else:
        total = await mgr.count_jobs()

    has_more = offset + limit < total
    if admitted_by_pair_token(request):
        summary = MobileCronJobsListResponse(
            items=_h._jobs_to_mobile_summaries(jobs),
            total=total,
            offset=offset,
            limit=limit,
            has_more=has_more,
        )
        return JSONResponse(content=summary.model_dump(mode="json"))

    job_ids = [j.id for j in jobs if j.monitor_config]
    monitor_states = await mgr.batch_get_monitor_states(job_ids) if job_ids else {}

    return CronJobsListResponse(
        items=_h._jobs_to_responses(jobs, monitor_states),
        total=total,
        offset=offset,
        limit=limit,
        has_more=has_more,
    )


@router.post("/", response_model=CronJobResponse, status_code=201)
async def create_job(body: CronJobCreate) -> CronJobResponse:
    await reject_if_risky(body.prompt)

    from app.platform_utils.sandbox.entitlements.entitlement_guard import (
        EntitlementGuardError,
    )
    from app.services.workflow_templates.validation import (
        validate_cron_workflow_template_binding,
    )

    _h._check_allowed_roots(body.allowed_roots)
    mgr = _h._get_manager()
    try:
        validate_cron_workflow_template_binding(
            body.workflow_template_id,
            body.workflow_template_args,
        )
        tools_allowed = normalize_cron_tools_allowed(body.tools_allowed)
        job = await mgr.create_job(
            name=body.name,
            job_type=body.job_type,
            schedule=_h._build_schedule(body.schedule),
            prompt=body.prompt,
            model=body.model,
            chat_id=body.chat_id,
            agent_id=body.agent_id,
            project_id=body.project_id,
            command=body.command,
            delivery=_h._delivery_from_request(body.delivery),
            failure_delivery=(_h._delivery_from_request(body.failure_delivery) if body.failure_delivery else None),
            failure_alert=_h._failure_alert_from_request(body.failure_alert),
            active_hours=_h._active_hours_from_request(body.active_hours),
            required_capabilities=(tuple(body.required_capabilities) if body.required_capabilities else ()),
            tools_allowed=tools_allowed,
            skill_ids=tuple(body.skill_ids) if body.skill_ids else (),
            allowed_roots=tuple(body.allowed_roots) if body.allowed_roots else (),
            triggers=_h._trigger_config_from_request(body.triggers),
            max_retries=body.max_retries,
            retry_backoff_ms=body.retry_backoff_ms,
            timeout_seconds=body.timeout_seconds,
            misfire_grace_seconds=body.misfire_grace_seconds,
            cooldown_seconds=body.cooldown_seconds,
            max_fires=body.max_fires,
            expires_at=body.expires_at,
            session_target=body.session_target,
            delete_after_run=body.delete_after_run,
            run_retention_days=body.run_retention_days,
            deduplicate=body.deduplicate,
            skip_if_active=body.skip_if_active,
            monitor_config=_h._monitor_config_from_request(body.monitor_config),
            context_from=tuple(body.context_from) if body.context_from else (),
            pre_condition_script=body.pre_condition_script,
            acceptance_criteria=(tuple(body.acceptance_criteria) if body.acceptance_criteria else ()),
            workflow_template_id=body.workflow_template_id,
            workflow_template_args=body.workflow_template_args,
        )
    except ValueError as e:
        if isinstance(e.__cause__, EntitlementGuardError):
            raise HTTPException(status_code=403, detail=str(e)) from e
        raise HTTPException(status_code=400, detail=str(e)) from e
    invalidate_ingress_requirement_cache()
    return _h._to_response(job)


@router.get("/{job_id}", response_model=CronJobResponse)
async def get_job(job_id: str) -> CronJobResponse:
    mgr = _h._get_manager()
    job = await mgr.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    state = await mgr.get_monitor_state(job_id) if job.monitor_config else None
    return _h._to_response(job, state)


@router.patch("/{job_id}", response_model=CronJobResponse)
async def update_job(job_id: str, body: CronJobUpdate) -> CronJobResponse:
    await reject_if_risky(body.prompt, session_id=job_id)

    from myrm_agent_harness.toolkits.cron.types import CronJobPatch

    from app.services.workflow_templates.validation import (
        validate_cron_workflow_template_binding,
    )

    _h._check_allowed_roots(body.allowed_roots)
    mgr = _h._get_manager()
    try:
        if body.workflow_template_id:
            validate_cron_workflow_template_binding(
                body.workflow_template_id,
                body.workflow_template_args,
            )
        elif "workflow_template_args" in body.model_fields_set and body.workflow_template_args is not None:
            existing = await mgr.get_job(job_id)
            if existing and existing.workflow_template_id:
                validate_cron_workflow_template_binding(
                    existing.workflow_template_id,
                    body.workflow_template_args,
                )
        tools_allowed: tuple[str, ...] | None = None
        clear_tools_allowed = False
        if "tools_allowed" in body.model_fields_set:
            if body.tools_allowed:
                tools_allowed = normalize_cron_tools_allowed(body.tools_allowed)
            else:
                clear_tools_allowed = True
        skill_ids: tuple[str, ...] | None = None
        clear_skill_ids = False
        if "skill_ids" in body.model_fields_set:
            if body.skill_ids:
                skill_ids = tuple(body.skill_ids)
            else:
                clear_skill_ids = True
        delivery_patch: DeliveryConfig | None = None
        failure_delivery_patch: DeliveryConfig | None = None
        failure_alert_patch: FailureAlertConfig | Literal[False] | None = None
        if body.delivery or body.failure_delivery or body.failure_alert is not None:
            existing = await mgr.get_job(job_id)
            delivery_secret = existing.delivery.secret if existing else None
            failure_delivery_secret = existing.failure_delivery.secret if existing and existing.failure_delivery else None
            failure_alert_secret: str | None = None
            if existing and existing.failure_alert and not isinstance(existing.failure_alert, bool):
                fa_delivery = existing.failure_alert.delivery
                failure_alert_secret = fa_delivery.secret if fa_delivery else None
            delivery_patch = _h._delivery_from_request(body.delivery, existing_secret=delivery_secret) if body.delivery else None
            failure_delivery_patch = (
                _h._delivery_from_request(
                    body.failure_delivery,
                    existing_secret=failure_delivery_secret,
                )
                if body.failure_delivery
                else None
            )
            failure_alert_patch = (
                _h._failure_alert_from_request(
                    body.failure_alert,
                    existing_delivery_secret=failure_alert_secret,
                )
                if body.failure_alert is not None
                else None
            )
        patch = CronJobPatch(
            name=body.name,
            status=body.status,
            schedule=_h._build_schedule(body.schedule) if body.schedule else None,
            prompt=body.prompt,
            model=body.model,
            agent_id=body.agent_id,
            project_id=body.project_id,
            clear_project_id=body.project_id is None and "project_id" in body.model_fields_set,
            command=body.command,
            delivery=delivery_patch,
            failure_delivery=failure_delivery_patch,
            clear_failure_delivery=body.failure_delivery is None and "failure_delivery" in body.model_fields_set,
            failure_alert=failure_alert_patch,
            clear_failure_alert=body.failure_alert is None and "failure_alert" in body.model_fields_set,
            active_hours=(_h._active_hours_from_request(body.active_hours) if body.active_hours else None),
            clear_active_hours=body.active_hours is None and "active_hours" in body.model_fields_set,
            required_capabilities=(tuple(body.required_capabilities) if body.required_capabilities is not None else None),
            tools_allowed=tools_allowed,
            clear_tools_allowed=clear_tools_allowed,
            skill_ids=skill_ids,
            clear_skill_ids=clear_skill_ids,
            allowed_roots=(tuple(body.allowed_roots) if body.allowed_roots is not None else None),
            triggers=(_h._trigger_config_from_request(body.triggers) if body.triggers else None),
            clear_triggers=body.triggers is None and "triggers" in body.model_fields_set,
            max_retries=body.max_retries,
            retry_backoff_ms=body.retry_backoff_ms,
            timeout_seconds=body.timeout_seconds,
            misfire_grace_seconds=body.misfire_grace_seconds,
            cooldown_seconds=body.cooldown_seconds,
            max_fires=body.max_fires,
            clear_max_fires=body.max_fires is None and "max_fires" in body.model_fields_set,
            expires_at=body.expires_at,
            clear_expires_at=body.expires_at is None and "expires_at" in body.model_fields_set,
            session_target=body.session_target,
            chat_id=body.chat_id,
            clear_chat_id=body.chat_id is None and "chat_id" in body.model_fields_set,
            delete_after_run=body.delete_after_run,
            run_retention_days=body.run_retention_days,
            deduplicate=body.deduplicate,
            skip_if_active=body.skip_if_active,
            monitor_config=(_h._monitor_config_from_request(body.monitor_config) if body.monitor_config else None),
            clear_monitor_config=body.monitor_config is None and "monitor_config" in body.model_fields_set,
            context_from=(tuple(body.context_from) if body.context_from is not None else None),
            clear_context_from=body.context_from is None
            and "context_from" in body.model_fields_set
            or (body.context_from is not None and len(body.context_from) == 0),
            pre_condition_script=body.pre_condition_script,
            clear_pre_condition_script=body.pre_condition_script is None and "pre_condition_script" in body.model_fields_set,
            acceptance_criteria=(tuple(body.acceptance_criteria) if body.acceptance_criteria else None),
            clear_acceptance_criteria=body.acceptance_criteria is None and "acceptance_criteria" in body.model_fields_set,
            workflow_template_id=body.workflow_template_id,
            workflow_template_args=body.workflow_template_args,
            clear_workflow_template=(body.workflow_template_id is None and "workflow_template_id" in body.model_fields_set),
        )
        job = await mgr.update_job(job_id, patch)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    invalidate_ingress_requirement_cache()
    return _h._to_response(job)


@router.delete("/{job_id}", status_code=204)
async def delete_job(job_id: str) -> None:
    mgr = _h._get_manager()
    deleted = await mgr.delete_job(job_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Job not found")
    invalidate_ingress_requirement_cache()
