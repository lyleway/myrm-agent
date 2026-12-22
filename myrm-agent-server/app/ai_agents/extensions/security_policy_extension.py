from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.extensions.protocols import AgentExtension

if TYPE_CHECKING:
    from langchain.agents.middleware import AgentMiddleware
    from langchain_core.tools import BaseTool
    from myrm_agent_harness.agent.base_agent import BaseAgent
    from myrm_agent_harness.agent.security.types import SecurityConfig

    from app.ai_agents.general_agent.agent import GeneralAgent

logger = logging.getLogger(__name__)


class SecurityPolicyExtension(AgentExtension):
    """Extension that configures the agent's security policies and PII handling."""

    def __init__(
        self,
        privacy_enabled: bool,
        privacy_s2_action: str,
        privacy_s3_action: str,
        channel_name: str,
        security_config_raw: dict[str, object] | None,
        agent_security_raw: dict[str, object] | None,
        declared_capabilities: Sequence[str],
        declared_allowed_roots: Sequence[str],
        privacy_custom_keywords_s2: list[str] | None = None,
        privacy_custom_keywords_s3: list[str] | None = None,
        privacy_custom_patterns_s2: list[str] | None = None,
        privacy_custom_patterns_s3: list[str] | None = None,
        privacy_sensitive_tools_s2: list[str] | None = None,
        privacy_sensitive_tools_s3: list[str] | None = None,
        privacy_deep_scan: bool = False,
        plan_confirm_enabled: bool = False,
    ) -> None:
        self.privacy_enabled = privacy_enabled
        self.privacy_s2_action = privacy_s2_action
        self.privacy_s3_action = privacy_s3_action
        self.privacy_deep_scan = privacy_deep_scan
        self.privacy_custom_keywords_s2 = tuple(privacy_custom_keywords_s2 or ())
        self.privacy_custom_keywords_s3 = tuple(privacy_custom_keywords_s3 or ())
        self.privacy_custom_patterns_s2 = tuple(privacy_custom_patterns_s2 or ())
        self.privacy_custom_patterns_s3 = tuple(privacy_custom_patterns_s3 or ())
        self.privacy_sensitive_tools_s2 = tuple(privacy_sensitive_tools_s2 or ())
        self.privacy_sensitive_tools_s3 = tuple(privacy_sensitive_tools_s3 or ())
        self.plan_confirm_enabled = plan_confirm_enabled
        self.channel_name = channel_name
        self.security_config_raw = security_config_raw
        self.agent_security_raw = agent_security_raw
        self.declared_capabilities = declared_capabilities
        self.declared_allowed_roots = declared_allowed_roots

    @property
    def name(self) -> str:
        return "SecurityPolicyExtension"

    def _build_security_config(self) -> "SecurityConfig":
        from myrm_agent_harness.agent.security.channel_presets import (
            build_channel_security_config,
        )
        from myrm_agent_harness.agent.security.types import PIIAction, PrivacyPolicy

        from app.config.deploy_mode import is_local_mode
        from app.core.security.pii_actions import coerce_pii_action

        privacy_policy = (
            PrivacyPolicy(
                enabled=self.privacy_enabled,
                s2_action=coerce_pii_action(self.privacy_s2_action, PIIAction.REDACT),
                s3_action=coerce_pii_action(self.privacy_s3_action, PIIAction.REDACT),
                custom_keywords_s2=self.privacy_custom_keywords_s2,
                custom_keywords_s3=self.privacy_custom_keywords_s3,
                custom_patterns_s2=self.privacy_custom_patterns_s2,
                custom_patterns_s3=self.privacy_custom_patterns_s3,
                sensitive_tools_s2=self.privacy_sensitive_tools_s2,
                sensitive_tools_s3=self.privacy_sensitive_tools_s3,
                deep_scan=self.privacy_deep_scan,
            )
            if self.privacy_enabled
            else None
        )

        security_config = build_channel_security_config(
            self.channel_name,
            self.security_config_raw,
            agent_security_raw=self.agent_security_raw,
            declared_capabilities=tuple(self.declared_capabilities),
            declared_allowed_roots=tuple(self.declared_allowed_roots),
            local_mode=is_local_mode(),
            privacy_policy=privacy_policy,
        )

        if self.plan_confirm_enabled and not security_config.plan_confirm_enabled:
            object.__setattr__(security_config, "plan_confirm_enabled", True)

        return security_config

    def apply_security_config(self, agent: BaseAgent) -> None:
        from dataclasses import is_dataclass

        built = self._build_security_config()
        cfg = agent.config
        if not is_dataclass(cfg) or isinstance(cfg, type):
            logger.warning(
                "apply_security_config skipped: unsupported config type=%s",
                type(cfg).__name__,
            )
            return
        agent.config = replace(cfg, security_config=built)
        logger.info(
            "apply_security_config agent=%s yolo=%s auto_mode=%s",
            getattr(cfg, "agent_id", ""),
            built.yolo_mode_enabled,
            built.auto_mode_enabled,
        )

    async def on_agent_init(self, agent: BaseAgent) -> None:
        self.apply_security_config(agent)

    async def on_agent_shutdown(self, agent: BaseAgent) -> None:
        pass

    def get_tools(self) -> list[BaseTool] | None:
        return None

    def get_middlewares(self) -> list[AgentMiddleware] | None:
        return None


async def sync_wrapper_security_from_store(agent_wrapper: "GeneralAgent") -> dict[str, object] | None:
    """Reload persisted securityConfig onto the wrapper before each stream turn.

    The request's own overlays (session preset, remote admission, /learn authoring) are layered back on top,
    so a saved config takes effect mid-session without loosening them. They are layered over a config that was
    never saved too: a resume takes over the overlay of the turn it continues after the wrapper was built, and
    the config it was built with does not carry that one. Returns the saved config as it was read, before the
    overlays (None: nothing is saved; a wrapper without overlays keeps the config it was built with).
    """
    from app.core.channel_bridge.config_cache import invalidate_user_configs_cache
    from app.core.channel_bridge.config_loader import load_user_configs

    invalidate_user_configs_cache()
    configs = await load_user_configs()
    if not configs:
        return None
    stored = dict(configs.security_config_dict) if configs.security_config_dict is not None else None
    overlay = agent_wrapper.security_overlay
    if overlay is not None:
        agent_wrapper.security_config_raw = overlay.apply(stored)
    elif stored is not None:
        agent_wrapper.security_config_raw = stored
    return stored


async def sync_wrapper_security_inputs(agent_wrapper: "GeneralAgent") -> dict[str, object] | None:
    """Reload what a turn's effective security policy is made of, so a Settings change applies to the next message.

    That is the agent's own overrides (re-read from its profile) and the saved securityConfig; every turn that
    judges a call, the model's and the user's own alike, starts from this. Returns the saved config as
    ``sync_wrapper_security_from_store`` does.
    """
    if agent_wrapper.agent_id:
        from app.services.agent.profile.profile_resolver import get_agent_profile_resolver

        resolved_profile = await get_agent_profile_resolver().resolve(agent_wrapper.agent_id)
        if resolved_profile is not None and resolved_profile.security_overrides:
            agent_wrapper.agent_security_raw = dict(resolved_profile.security_overrides)
    return await sync_wrapper_security_from_store(agent_wrapper)


def refresh_wrapper_security_config(agent_wrapper: "GeneralAgent") -> None:
    """Re-apply merged security policy on a POOLED SkillAgent before each stream turn.

    An agent that has not run yet applies the policy it was built with once more when it first runs, after this
    refresh (``SecurityPolicyExtension.on_agent_init``): the refresh decides the turns of an agent that already ran,
    and the params an agent is built from must already carry the saved securityConfig.
    """
    skill_agent = agent_wrapper.agent
    if skill_agent is None:
        return
    SecurityPolicyExtension(
        privacy_enabled=agent_wrapper.privacy_enabled,
        privacy_s2_action=agent_wrapper.privacy_s2_action,
        privacy_s3_action=agent_wrapper.privacy_s3_action,
        privacy_custom_keywords_s2=agent_wrapper.privacy_custom_keywords_s2,
        privacy_custom_keywords_s3=agent_wrapper.privacy_custom_keywords_s3,
        privacy_custom_patterns_s2=agent_wrapper.privacy_custom_patterns_s2,
        privacy_custom_patterns_s3=agent_wrapper.privacy_custom_patterns_s3,
        privacy_sensitive_tools_s2=agent_wrapper.privacy_sensitive_tools_s2,
        privacy_sensitive_tools_s3=agent_wrapper.privacy_sensitive_tools_s3,
        privacy_deep_scan=agent_wrapper.privacy_deep_scan,
        plan_confirm_enabled=agent_wrapper.enable_plan_confirm,
        channel_name=agent_wrapper.channel_name,
        security_config_raw=agent_wrapper.security_config_raw or {},
        agent_security_raw=agent_wrapper.agent_security_raw or {},
        declared_capabilities=list(agent_wrapper.declared_capabilities),
        declared_allowed_roots=list(agent_wrapper.declared_allowed_roots),
    ).apply_security_config(skill_agent)
