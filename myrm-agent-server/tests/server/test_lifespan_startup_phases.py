"""The startup phases run their boot steps in order, and a failing step costs the server only what it should.

Every subsystem a phase boots is replaced by a recorder at the module that owns it, so these tests pin the
orchestration itself: the order the steps run in, the one failure that stops startup (the feature flags), the
failures that are logged and skipped, and what each step is handed.
"""

from __future__ import annotations

import importlib
import inspect
import logging
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config.settings import settings
from app.core.security.llm_reviewer import DynamicLLMSecurityReviewer
from app.server.lifespan import startup, state

_STARTUP = "app.server.lifespan.startup"
_CONTROL_PLANE_URL = "https://cp.example.com:8443/api"
_REGISTER_REVIEWER = "myrm_agent_harness.agent.middlewares.approval.batch_processor.register_security_reviewer"
_REGISTER_BLOCKED_HOST = "myrm_agent_harness.api.security.register_blocked_hostnames"


class _FakeSession:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Boot:
    """Swaps boot steps for recorders, so a phase runs without booting a single subsystem."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[str] = []
        self._monkeypatch = monkeypatch

    def stub(self, target: str, *, result: object = None, error: Exception | None = None) -> None:
        """Replace ``target`` (a dotted path) by a recorder of the same sync/async kind; ``error`` makes it fail."""
        owner, name = target.rsplit(".", 1)
        is_async = inspect.iscoroutinefunction(getattr(importlib.import_module(owner), name))

        def run(*args: object, **kwargs: object) -> object:
            self.calls.append(name)
            if error is not None:
                raise error
            return result

        async def run_async(*args: object, **kwargs: object) -> object:
            return run(*args, **kwargs)

        self._monkeypatch.setattr(target, run_async if is_async else run)


def _names(steps: tuple[tuple[str, object], ...]) -> list[str]:
    return [target.rsplit(".", 1)[1] for target, _ in steps]


# --------------------------------------------------------------------------------------------------------------------
# Phase 1a: the sequential phase
# --------------------------------------------------------------------------------------------------------------------

# Each step with what it hands back, in the order the phase calls them.
_PHASE_1A_STEPS: tuple[tuple[str, object], ...] = (
    ("app.platform_utils.persistent_root.configure_persistent_root_for_local_dev", None),
    ("app.services.instance_archive.run_pending_promotion", None),
    (f"{_STARTUP}.init_database", None),
    ("app.services.chat.compact.compression_streak.register_chat_compression_streak_store", None),
    ("myrm_agent_harness.api.hooks.set_client_attribution", None),
    ("app.platform_utils.sandbox.saas_providers_seed.seed_saas_platform_providers_if_needed", None),
    (f"{_STARTUP}._register_db_pool_metrics_task", None),
    ("app.services.features.registration.register_all_features", None),
    ("app.services.features.feature_config_service.load_user_overrides", {}),
    ("app.services.features.feature_config_service.sanitize_user_overrides", {}),
    ("myrm_agent_harness.core.features.init_features", SimpleNamespace(enabled_features=lambda: ["web_fetch"])),
    ("app.services.config.migration.seal_stored_configs", None),
    ("app.services.config.key_consolidation.consolidate_split_providers_keys", {"merged": 1}),
    ("app.database.connection.get_session", _FakeSession()),
    ("app.services.integrations.retired_provider_oauth_purge.purge_retired_provider_credentials", None),
    ("app.services.config.retired_audio_settings.migrate_retired_audio_settings", 2),
    ("app.services.config.web_fetch_escalation_keys.migrate_web_fetch_escalation_keys", True),
    ("myrm_agent_harness.api.hooks.set_api_key_refresher", None),
    ("app.core.infra.tls_config.apply_tls_config_from_db", None),
    ("app.core.security.privacy_policy_sync.apply_privacy_policy_from_db", None),
    (_REGISTER_BLOCKED_HOST, None),
)

# Steps whose failure is logged while startup carries on, with the line the failure leaves behind.
_SURVIVED_FAILURES: tuple[tuple[str, str], ...] = (
    ("app.services.instance_archive.run_pending_promotion", "Pending instance swap failed"),
    (
        "app.platform_utils.sandbox.saas_providers_seed.seed_saas_platform_providers_if_needed",
        "SaaS provider seed skipped",
    ),
    ("app.services.config.migration.seal_stored_configs", "Config encryption migration failed"),
    ("app.services.config.key_consolidation.consolidate_split_providers_keys", "Providers key consolidation failed"),
    (
        "app.services.integrations.retired_provider_oauth_purge.purge_retired_provider_credentials",
        "Retired provider OAuth credential purge failed",
    ),
    ("app.services.config.retired_audio_settings.migrate_retired_audio_settings", "Retired audio settings migration failed"),
    (
        "app.services.config.web_fetch_escalation_keys.migrate_web_fetch_escalation_keys",
        "Web fetch escalation key migration failed",
    ),
    ("myrm_agent_harness.api.hooks.set_api_key_refresher", "Subscription token refresher registration failed"),
    ("app.core.infra.tls_config.apply_tls_config_from_db", "TLS config from DB skipped"),
    (
        "app.core.security.privacy_policy_sync.apply_privacy_policy_from_db",
        "Privacy policy from saved settings failed to apply",
    ),
    (_REGISTER_BLOCKED_HOST, "Control plane SSRF registration skipped"),
)


def _boot_phase_1a(monkeypatch: pytest.MonkeyPatch, *, control_plane_url: str = _CONTROL_PLANE_URL) -> _Boot:
    boot = _Boot(monkeypatch)
    for target, result in _PHASE_1A_STEPS:
        boot.stub(target, result=result)
    boot.stub(f"{_STARTUP}.recover_failed_init")
    monkeypatch.setattr(settings.control_plane, "url", control_plane_url)
    return boot


@pytest.mark.asyncio
async def test_phase_1a_runs_every_boot_step_in_order(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=state.logger.name)
    boot = _boot_phase_1a(monkeypatch)

    await startup._phase_1a_sequential()

    assert boot.calls == _names(_PHASE_1A_STEPS)
    for report in (
        "Database initialized",
        "Client attribution registered",
        "Feature flags initialized (1 enabled)",
        "Providers key consolidation complete",
        "Retired audio settings migration rewrote 2 row(s)",
        "Web fetch escalation settings migrated",
        "Registered control plane host 'cp.example.com'",
    ):
        assert report in caplog.text


@pytest.mark.asyncio
async def test_phase_1a_reports_the_instance_swap_it_applied(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=state.logger.name)
    boot = _boot_phase_1a(monkeypatch)
    swap = SimpleNamespace(operation=SimpleNamespace(value="import"), status=SimpleNamespace(value="done"))
    boot.stub("app.services.instance_archive.run_pending_promotion", result=swap)

    await startup._phase_1a_sequential()

    assert "Instance import: done" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("failing_step", "logged"), _SURVIVED_FAILURES, ids=[step for step, _ in _SURVIVED_FAILURES])
async def test_phase_1a_survives_a_failing_step(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failing_step: str, logged: str
) -> None:
    caplog.set_level(logging.DEBUG, logger=state.logger.name)
    boot = _boot_phase_1a(monkeypatch)
    boot.stub(failing_step, error=RuntimeError("boom"))

    await startup._phase_1a_sequential()

    assert logged in caplog.text
    assert boot.calls[-1] == "register_blocked_hostnames"


@pytest.mark.asyncio
async def test_phase_1a_hands_a_failed_database_init_to_recovery(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    boot = _boot_phase_1a(monkeypatch)
    failure = RuntimeError("disk full")
    recovered: list[Exception] = []

    async def recover(error: Exception) -> None:
        recovered.append(error)

    boot.stub(f"{_STARTUP}.init_database", error=failure)
    monkeypatch.setattr(startup, "recover_failed_init", recover)

    await startup._phase_1a_sequential()

    assert recovered == [failure]
    assert "Database initialization failed" in caplog.text
    assert boot.calls[-1] == "register_blocked_hostnames"


@pytest.mark.asyncio
async def test_phase_1a_stops_startup_when_the_feature_flags_fail(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    boot = _boot_phase_1a(monkeypatch)
    boot.stub("app.services.features.registration.register_all_features", error=RuntimeError("flags broke"))

    with pytest.raises(RuntimeError, match="flags broke"):
        await startup._phase_1a_sequential()

    assert "Feature flags initialization failed" in caplog.text
    assert "seal_stored_configs" not in boot.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "blocked"),
    [("", []), ("not-a-url", []), (_CONTROL_PLANE_URL, ["cp.example.com"])],
    ids=["no-control-plane", "url-without-host", "host-blocked"],
)
async def test_phase_1a_blocks_only_a_configured_control_plane_host(
    monkeypatch: pytest.MonkeyPatch, url: str, blocked: list[str]
) -> None:
    _boot_phase_1a(monkeypatch, control_plane_url=url)
    registered: list[str] = []
    monkeypatch.setattr(_REGISTER_BLOCKED_HOST, registered.append)

    await startup._phase_1a_sequential()

    assert registered == blocked


# --------------------------------------------------------------------------------------------------------------------
# Phase 1b: the parallel phase
# --------------------------------------------------------------------------------------------------------------------

_CREATE_CHECKPOINTER = "myrm_agent_harness.runtime.checkpointing.factory.create_checkpointer"
_CREATE_WORKSPACE = "myrm_agent_harness.toolkits.code_execution.create_workspace_service"
_VAULT_SERVICE = "app.services.security.vault_credential_service.VaultCredentialService"

# Boot steps the phase gathers, with the label a failure of each is logged under.
_GATHERED_STEPS: tuple[tuple[str, str], ...] = (
    (f"{_STARTUP}._apply_code_execution_config", "Code execution config"),
    (_CREATE_CHECKPOINTER, "Checkpointer"),
    ("app.core.skills.state_manager_instance.init_state_manager", "State manager"),
    (f"{_STARTUP}.init_allowlist_store", "Allowlist store"),
    (f"{_STARTUP}.init_workspace_trust_store", "Workspace trust store"),
    ("app.core.skills.gates.permission_logger.start_permission_logger", "Permission logger"),
    (_CREATE_WORKSPACE, "Context cleanup"),
    ("app.core.infra.idle_handlers.register_all_idle_handlers", "Idle handlers"),
    (f"{_STARTUP}.init_prebuilt_skills", "Prebuilt skills"),
    ("app.services.agent.builtin_specs.builtin_initializer.initialize_builtin_agents", "Built-in agents"),
    ("app.lifecycle.harness_bridge.setup_harness_bridge", "Harness event bridge"),
    ("app.services.wiki.vault.init_wiki_vault_at_startup", "Wiki vault"),
)
_POLICY_STEPS = (
    "myrm_agent_harness.api.security.load_managed_approval_policy_from_env",
    "myrm_agent_harness.api.security.configure_process_managed_approval_policy",
)


async def _checkpointer_cleanup() -> None:
    return None


class _Scheduler:
    def __init__(self, root: Path, interval_hours: int) -> None:
        self.root = root
        self.interval_hours = interval_hours
        self.started = False

    def start(self) -> None:
        self.started = True


@dataclass
class _Phase1b:
    """What a stubbed parallel phase left behind."""

    boot: _Boot
    reviewers: list[object] = field(default_factory=list)
    vault_syncs: int = 0


def _boot_phase_1b(monkeypatch: pytest.MonkeyPatch, sandboxes_root: Path, *, vault_failure: Exception | None = None) -> _Phase1b:
    """Every gathered step stubbed, with the approval layer and the vault recording what they are handed."""
    phase = _Phase1b(boot=_Boot(monkeypatch))
    for step in (*_POLICY_STEPS, "app.platform_utils.set_checkpointer"):
        phase.boot.stub(step)
    for target, _ in _GATHERED_STEPS:
        phase.boot.stub(target)
    phase.boot.stub(_CREATE_CHECKPOINTER, result=(object(), _checkpointer_cleanup))
    phase.boot.stub(_CREATE_WORKSPACE, result=SimpleNamespace(workspaces_root=sandboxes_root))

    class Vault:
        async def sync_all_to_vault(self) -> None:
            phase.vault_syncs += 1
            if vault_failure is not None:
                raise vault_failure

    monkeypatch.setattr(_REGISTER_REVIEWER, phase.reviewers.append)
    monkeypatch.setattr("myrm_agent_harness.runtime.context.cleanup_task.ContextCleanupScheduler", _Scheduler)
    monkeypatch.setattr(_VAULT_SERVICE, Vault)
    monkeypatch.setattr(state, "_checkpointer_cleanup", None)
    monkeypatch.setattr(state, "_context_cleanup_scheduler_instance", None)
    return phase


@pytest.mark.asyncio
async def test_phase_1b_boots_every_task_and_hands_the_reviewer_to_the_approval_layer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    phase = _boot_phase_1b(monkeypatch, tmp_path)

    await startup._phase_1b_parallel()

    assert phase.boot.calls[:2] == [step.rsplit(".", 1)[1] for step in _POLICY_STEPS]
    assert set(phase.boot.calls) >= {target.rsplit(".", 1)[1] for target, _ in _GATHERED_STEPS}
    assert [type(reviewer) for reviewer in phase.reviewers] == [DynamicLLMSecurityReviewer]
    assert phase.vault_syncs == 1
    assert state._checkpointer_cleanup is _checkpointer_cleanup


@pytest.mark.asyncio
async def test_phase_1b_starts_the_context_cleanup_where_sandboxes_exist(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _boot_phase_1b(monkeypatch, tmp_path)

    await startup._phase_1b_parallel()

    scheduler = state._context_cleanup_scheduler_instance
    assert isinstance(scheduler, _Scheduler)
    assert scheduler.started
    assert scheduler.root == tmp_path


@pytest.mark.asyncio
async def test_phase_1b_starts_no_context_cleanup_without_a_sandboxes_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _boot_phase_1b(monkeypatch, tmp_path / "absent")

    await startup._phase_1b_parallel()

    assert state._context_cleanup_scheduler_instance is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("failing_step", "label"), _GATHERED_STEPS, ids=[label for _, label in _GATHERED_STEPS])
async def test_phase_1b_logs_a_failed_task_under_its_label_and_boots_the_rest(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path, failing_step: str, label: str
) -> None:
    phase = _boot_phase_1b(monkeypatch, tmp_path)
    phase.boot.stub(failing_step, error=RuntimeError("boom"))

    await startup._phase_1b_parallel()

    assert f"{label} initialization failed: boom" in caplog.text
    assert len(phase.reviewers) == 1
    assert phase.vault_syncs == 1


@pytest.mark.asyncio
async def test_phase_1b_survives_a_reviewer_that_cannot_be_registered(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    phase = _boot_phase_1b(monkeypatch, tmp_path)

    def refuse(reviewer: object) -> None:
        raise RuntimeError("approval layer unavailable")

    monkeypatch.setattr(_REGISTER_REVIEWER, refuse)

    await startup._phase_1b_parallel()

    assert "Failed to initialize DynamicLLMSecurityReviewer: approval layer unavailable" in caplog.text
    assert phase.vault_syncs == 1


@pytest.mark.asyncio
async def test_phase_1b_survives_a_vault_sync_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    phase = _boot_phase_1b(monkeypatch, tmp_path, vault_failure=RuntimeError("vault locked"))

    await startup._phase_1b_parallel()

    assert "Failed to sync Vault Credentials: vault locked" in caplog.text
    assert len(phase.reviewers) == 1
