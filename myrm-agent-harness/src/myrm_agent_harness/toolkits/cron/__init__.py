"""Cron scheduling toolkit.

Protocol-first design: the framework defines scheduling logic, CRUD management,
agent tools, and 5 protocols.  Concrete storage backends, agent runners,
delivery channels, and trigger providers are injected by the application layer.

Provides:
- CronScheduler: precise timer-based scheduling engine with watchdog and stagger
- CronManager: CRUD orchestration with validation and scheduler notification
- CronManagerPort: the job operations the agent tools and the heartbeat call, satisfied by CronManager or a wrapper of it
- Heartbeat: one-call enable/disable for periodic agent self-checks
- ShellJobRunner: built-in runner for shell-type jobs
- InMemoryCronStore: built-in in-memory store for development and testing
- WebhookDelivery: built-in webhook delivery with HMAC signing
- Protocols: CronStore, JobRunner, ResultDelivery, ConcurrencyLock, TriggerProvider, StreamListener
- Triggers: EventTrigger, SystemEventTrigger, WebhookTrigger, PollTrigger, StreamTrigger


[INPUT]
- cron.blueprint_job_spec::BlueprintJobSpec (POS: job definition a blueprint filler hands to the cron agent tool)
- cron.delivery::WebhookDelivery (POS: webhook delivery with HMAC signing)
- cron.engine.scheduler::CronScheduler (POS: timer-based scheduling engine)
- cron.heartbeat (POS: periodic agent self-check utilities)
- cron.manager::CronManager (POS: cron CRUD orchestration layer)
- cron.manager_port::CronManagerPort (POS: the manager operations the cron agent tools and the heartbeat call)
- cron.protocols (POS: cron protocol definitions — store, runner, delivery, lock, trigger)
- cron.run_status_filter::matching_run_statuses (POS: the stored statuses a run-history status filter selects)
- cron.runners::ShellJobRunner (POS: built-in shell job runner)
- cron.stores::InMemoryCronStore (POS: in-memory store for dev/test)
- cron.situation (POS: Situation Report — pluggable context aggregator for heartbeat ticks)
- cron.triggers (POS: event trigger definitions)
- cron.types (POS: cron data models)

[OUTPUT]
- CronScheduler, CronManager: core scheduling components
- CronManagerPort: the typing contract of the manager for tools, heartbeat and application wrappers
- Heartbeat utilities: enable_heartbeat, disable_heartbeat, get_heartbeat_status, etc.
- Protocols: CronStore, JobRunner, ResultDelivery, ConcurrencyLock, TriggerProvider, StreamListener
- Notices: CronNotice, CronNoticeKind, CronNoticeCallback
- Run history: matching_run_statuses (what a status filter selects: ``error`` includes circuit breaks)
- Built-in implementations: ShellJobRunner, InMemoryCronStore, WebhookDelivery
- Triggers: EventTrigger, SystemEventTrigger, WebhookTrigger, PollTrigger, StreamTrigger, TriggerConfig
- Situation Report: SituationSection, SituationReportBuilder, SituationContext
- Types: CronJob, CronJobPatch, CronConfig, JobStatus, JobType, PauseReason, ScheduleKind, SYSTEM_JOB_NAME_PREFIX, is_system_job_name, etc.
- Blueprint contract: BlueprintJobSpec

[POS]
Cron toolkit entry point. Aggregates scheduling engine, CRUD manager, protocols, built-in
implementations, triggers, situation report aggregator, and data models for the protocol-first
cron framework.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.cron._cron_tool_description import (
        CRON_MANAGE_TOOL_DESCRIPTION_EN,
        CRON_MANAGE_TOOL_DESCRIPTION_ZH,
        DEFAULT_CRON_TOOL_DESCRIPTION_LOCALE,
        resolve_cron_tool_description,
    )
    from myrm_agent_harness.toolkits.cron.blueprint_job_spec import BlueprintJobSpec
    from myrm_agent_harness.toolkits.cron.delivery import WebhookDelivery
    from myrm_agent_harness.toolkits.cron.engine.connector_health import (
        ConnectorErrorCategory,
        ConnectorFailureDetail,
        classify_connector_error,
        delivery_target_key,
        redact_connector_url,
    )
    from myrm_agent_harness.toolkits.cron.engine.scheduler import CronScheduler
    from myrm_agent_harness.toolkits.cron.heartbeat import (
        HEARTBEAT_JOB_NAME,
        HeartbeatStatus,
        disable_heartbeat,
        enable_heartbeat,
        get_heartbeat_status,
    )
    from myrm_agent_harness.toolkits.cron.manager import CronManager
    from myrm_agent_harness.toolkits.cron.manager_port import CronManagerPort
    from myrm_agent_harness.toolkits.cron.protocols import (
        ConcurrencyLock,
        CronNoticeCallback,
        CronStore,
        JobRunner,
        ResultDelivery,
        StreamListener,
        TriggerProvider,
    )
    from myrm_agent_harness.toolkits.cron.run_status_filter import matching_run_statuses
    from myrm_agent_harness.toolkits.cron.runners import NotificationRunner, RouterJobRunner, ShellJobRunner
    from myrm_agent_harness.toolkits.cron.situation import SituationContext, SituationReportBuilder, SituationSection
    from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore
    from myrm_agent_harness.toolkits.cron.triggers import (
        EventTrigger,
        PollTrigger,
        StreamProtocol,
        StreamTrigger,
        SystemEventTrigger,
        TriggerConfig,
        TriggerKind,
        WebhookTrigger,
        dict_to_trigger_config,
        generate_webhook_path,
        generate_webhook_secret,
        trigger_config_to_dict,
    )
    from myrm_agent_harness.toolkits.cron.types import (
        SYSTEM_JOB_NAME_PREFIX,
        CronConfig,
        CronJob,
        CronJobPatch,
        CronNotice,
        CronNoticeKind,
        CronRunRecord,
        DeliveryConfig,
        DeliveryStatus,
        FailureAlertConfig,
        JobResult,
        JobStatus,
        JobType,
        PauseReason,
        RunNowOutcome,
        RunStatus,
        Schedule,
        ScheduleKind,
        SessionTarget,
        TransientErrorKind,
        is_system_job_name,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "CRON_MANAGE_TOOL_DESCRIPTION_EN": ("myrm_agent_harness.toolkits.cron._cron_tool_description", "CRON_MANAGE_TOOL_DESCRIPTION_EN"),
    "CRON_MANAGE_TOOL_DESCRIPTION_ZH": ("myrm_agent_harness.toolkits.cron._cron_tool_description", "CRON_MANAGE_TOOL_DESCRIPTION_ZH"),
    "DEFAULT_CRON_TOOL_DESCRIPTION_LOCALE": ("myrm_agent_harness.toolkits.cron._cron_tool_description", "DEFAULT_CRON_TOOL_DESCRIPTION_LOCALE"),
    "HEARTBEAT_JOB_NAME": ("myrm_agent_harness.toolkits.cron.heartbeat", "HEARTBEAT_JOB_NAME"),
    "SYSTEM_JOB_NAME_PREFIX": ("myrm_agent_harness.toolkits.cron.types", "SYSTEM_JOB_NAME_PREFIX"),
    "BlueprintJobSpec": ("myrm_agent_harness.toolkits.cron.blueprint_job_spec", "BlueprintJobSpec"),
    "ConcurrencyLock": ("myrm_agent_harness.toolkits.cron.protocols", "ConcurrencyLock"),
    "ConnectorErrorCategory": ("myrm_agent_harness.toolkits.cron.engine.connector_health", "ConnectorErrorCategory"),
    "ConnectorFailureDetail": ("myrm_agent_harness.toolkits.cron.engine.connector_health", "ConnectorFailureDetail"),
    "CronConfig": ("myrm_agent_harness.toolkits.cron.types", "CronConfig"),
    "CronJob": ("myrm_agent_harness.toolkits.cron.types", "CronJob"),
    "CronJobPatch": ("myrm_agent_harness.toolkits.cron.types", "CronJobPatch"),
    "CronManager": ("myrm_agent_harness.toolkits.cron.manager", "CronManager"),
    "CronManagerPort": ("myrm_agent_harness.toolkits.cron.manager_port", "CronManagerPort"),
    "CronNotice": ("myrm_agent_harness.toolkits.cron.types", "CronNotice"),
    "CronNoticeCallback": ("myrm_agent_harness.toolkits.cron.protocols", "CronNoticeCallback"),
    "CronNoticeKind": ("myrm_agent_harness.toolkits.cron.types", "CronNoticeKind"),
    "CronRunRecord": ("myrm_agent_harness.toolkits.cron.types", "CronRunRecord"),
    "CronScheduler": ("myrm_agent_harness.toolkits.cron.engine.scheduler", "CronScheduler"),
    "CronStore": ("myrm_agent_harness.toolkits.cron.protocols", "CronStore"),
    "DeliveryConfig": ("myrm_agent_harness.toolkits.cron.types", "DeliveryConfig"),
    "DeliveryStatus": ("myrm_agent_harness.toolkits.cron.types", "DeliveryStatus"),
    "EventTrigger": ("myrm_agent_harness.toolkits.cron.triggers", "EventTrigger"),
    "FailureAlertConfig": ("myrm_agent_harness.toolkits.cron.types", "FailureAlertConfig"),
    "HeartbeatStatus": ("myrm_agent_harness.toolkits.cron.heartbeat", "HeartbeatStatus"),
    "InMemoryCronStore": ("myrm_agent_harness.toolkits.cron.stores", "InMemoryCronStore"),
    "JobResult": ("myrm_agent_harness.toolkits.cron.types", "JobResult"),
    "JobRunner": ("myrm_agent_harness.toolkits.cron.protocols", "JobRunner"),
    "JobStatus": ("myrm_agent_harness.toolkits.cron.types", "JobStatus"),
    "JobType": ("myrm_agent_harness.toolkits.cron.types", "JobType"),
    "NotificationRunner": ("myrm_agent_harness.toolkits.cron.runners", "NotificationRunner"),
    "PauseReason": ("myrm_agent_harness.toolkits.cron.types", "PauseReason"),
    "PollTrigger": ("myrm_agent_harness.toolkits.cron.triggers", "PollTrigger"),
    "ResultDelivery": ("myrm_agent_harness.toolkits.cron.protocols", "ResultDelivery"),
    "RouterJobRunner": ("myrm_agent_harness.toolkits.cron.runners", "RouterJobRunner"),
    "RunNowOutcome": ("myrm_agent_harness.toolkits.cron.types", "RunNowOutcome"),
    "RunStatus": ("myrm_agent_harness.toolkits.cron.types", "RunStatus"),
    "Schedule": ("myrm_agent_harness.toolkits.cron.types", "Schedule"),
    "ScheduleKind": ("myrm_agent_harness.toolkits.cron.types", "ScheduleKind"),
    "SessionTarget": ("myrm_agent_harness.toolkits.cron.types", "SessionTarget"),
    "ShellJobRunner": ("myrm_agent_harness.toolkits.cron.runners", "ShellJobRunner"),
    "SituationContext": ("myrm_agent_harness.toolkits.cron.situation", "SituationContext"),
    "SituationReportBuilder": ("myrm_agent_harness.toolkits.cron.situation", "SituationReportBuilder"),
    "SituationSection": ("myrm_agent_harness.toolkits.cron.situation", "SituationSection"),
    "StreamListener": ("myrm_agent_harness.toolkits.cron.protocols", "StreamListener"),
    "StreamProtocol": ("myrm_agent_harness.toolkits.cron.triggers", "StreamProtocol"),
    "StreamTrigger": ("myrm_agent_harness.toolkits.cron.triggers", "StreamTrigger"),
    "SystemEventTrigger": ("myrm_agent_harness.toolkits.cron.triggers", "SystemEventTrigger"),
    "TransientErrorKind": ("myrm_agent_harness.toolkits.cron.types", "TransientErrorKind"),
    "TriggerConfig": ("myrm_agent_harness.toolkits.cron.triggers", "TriggerConfig"),
    "TriggerKind": ("myrm_agent_harness.toolkits.cron.triggers", "TriggerKind"),
    "TriggerProvider": ("myrm_agent_harness.toolkits.cron.protocols", "TriggerProvider"),
    "WebhookDelivery": ("myrm_agent_harness.toolkits.cron.delivery", "WebhookDelivery"),
    "WebhookTrigger": ("myrm_agent_harness.toolkits.cron.triggers", "WebhookTrigger"),
    "classify_connector_error": ("myrm_agent_harness.toolkits.cron.engine.connector_health", "classify_connector_error"),
    "delivery_target_key": ("myrm_agent_harness.toolkits.cron.engine.connector_health", "delivery_target_key"),
    "dict_to_trigger_config": ("myrm_agent_harness.toolkits.cron.triggers", "dict_to_trigger_config"),
    "disable_heartbeat": ("myrm_agent_harness.toolkits.cron.heartbeat", "disable_heartbeat"),
    "enable_heartbeat": ("myrm_agent_harness.toolkits.cron.heartbeat", "enable_heartbeat"),
    "generate_webhook_path": ("myrm_agent_harness.toolkits.cron.triggers", "generate_webhook_path"),
    "generate_webhook_secret": ("myrm_agent_harness.toolkits.cron.triggers", "generate_webhook_secret"),
    "get_heartbeat_status": ("myrm_agent_harness.toolkits.cron.heartbeat", "get_heartbeat_status"),
    "is_system_job_name": ("myrm_agent_harness.toolkits.cron.types", "is_system_job_name"),
    "matching_run_statuses": ("myrm_agent_harness.toolkits.cron.run_status_filter", "matching_run_statuses"),
    "redact_connector_url": ("myrm_agent_harness.toolkits.cron.engine.connector_health", "redact_connector_url"),
    "resolve_cron_tool_description": ("myrm_agent_harness.toolkits.cron._cron_tool_description", "resolve_cron_tool_description"),
    "trigger_config_to_dict": ("myrm_agent_harness.toolkits.cron.triggers", "trigger_config_to_dict"),
}

__all__ = [
    "CRON_MANAGE_TOOL_DESCRIPTION_EN",
    "CRON_MANAGE_TOOL_DESCRIPTION_ZH",
    "DEFAULT_CRON_TOOL_DESCRIPTION_LOCALE",
    "HEARTBEAT_JOB_NAME",
    "SYSTEM_JOB_NAME_PREFIX",
    "BlueprintJobSpec",
    "ConcurrencyLock",
    "ConnectorErrorCategory",
    "ConnectorFailureDetail",
    "CronConfig",
    "CronJob",
    "CronJobPatch",
    "CronManager",
    "CronManagerPort",
    "CronNotice",
    "CronNoticeCallback",
    "CronNoticeKind",
    "CronRunRecord",
    "CronScheduler",
    "CronStore",
    "DeliveryConfig",
    "DeliveryStatus",
    "EventTrigger",
    "FailureAlertConfig",
    "HeartbeatStatus",
    "InMemoryCronStore",
    "JobResult",
    "JobRunner",
    "JobStatus",
    "JobType",
    "NotificationRunner",
    "PauseReason",
    "PollTrigger",
    "ResultDelivery",
    "RouterJobRunner",
    "RunNowOutcome",
    "RunStatus",
    "Schedule",
    "ScheduleKind",
    "SessionTarget",
    "ShellJobRunner",
    "SituationContext",
    "SituationReportBuilder",
    "SituationSection",
    "StreamListener",
    "StreamProtocol",
    "StreamTrigger",
    "SystemEventTrigger",
    "TransientErrorKind",
    "TriggerConfig",
    "TriggerKind",
    "TriggerProvider",
    "WebhookDelivery",
    "WebhookTrigger",
    "classify_connector_error",
    "delivery_target_key",
    "dict_to_trigger_config",
    "disable_heartbeat",
    "enable_heartbeat",
    "generate_webhook_path",
    "generate_webhook_secret",
    "get_heartbeat_status",
    "is_system_job_name",
    "matching_run_statuses",
    "redact_connector_url",
    "resolve_cron_tool_description",
    "trigger_config_to_dict",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
