"""[INPUT]
- myrm_agent_harness.core.config.gateway::ToolGatewayConfig (POS: 工具网关配置契约)
- myrm_agent_harness.core.artifacts.paths::resolve_workspace_downloads_dir (POS: Single source of truth for the on-disk layout of the artifact vault and of browser downloads under a task workspace root.)
- myrm_agent_harness.agent.security.engine::evaluate_tool_call (POS: Layers 1–5 of the security architecture. Pure deterministic evaluation — no side effects, no I/O, trivially testable.)
- myrm_agent_harness.core.security.tool_registry::resolve_permission_type (POS: tool safety registry: the permission type a tool call is judged under)
- myrm_agent_harness.toolkits.browser.session::DownloadConfig (POS: download settings of a browser session: where files go, how much, and the policy for downloads a page starts)
- myrm_agent_harness.toolkits.computer_use.types::ImageConstraints, GPT4V_IMAGE_CONSTRAINTS, CLAUDE_OPUS_47_IMAGE_CONSTRAINTS (POS: Shared type definitions consumed by all computer_use submodules.)

[OUTPUT]
- _should_mount_ask_question_tool: Return True when structured HITL clarification is safe and product-appropriate.
- _configured_media_api_key: _configured_media_api_key
- _gateway_settings: The saved gateway settings of a media engine under the snake_case names its config is built from
- _media_gateway_configured: _media_gateway_configured
- _is_media_credential_configured: _is_media_credential_configured
- _video_generation_credential_configured: _video_generation_credential_configured
- _media_api_key: The saved API key of a media engine as the secret its config holds
- _media_gateway: The saved tool gateway settings of a media engine as its validated config
- _select_image_constraints: Select optimal ImageConstraints based on model family.
- _build_download_config: Download support of a chat's browser: its folder under the workspace and the policy for downloads a page starts.
- _build_script_step_policy: The permission each step of a chat's browser script is judged under: the one its standalone tool gets.

[POS]
只放无 self 依赖的判断/构造工具，供各工具族 mixin 复用。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from myrm_agent_harness.core.config.gateway import ToolGatewayConfig
from pydantic import SecretStr

if TYPE_CHECKING:
    from myrm_agent_harness.agent.security.types import PermissionAction, SecurityConfig
    from myrm_agent_harness.toolkits.browser.session import DownloadConfig
    from myrm_agent_harness.toolkits.computer_use.types import ImageConstraints

    from app.ai_agents.agents import (
        VideoGenerationParams,
    )

logger = logging.getLogger(__name__)

_BROWSER_MANAGE_TOOL = "browser_manage_tool"


def _should_mount_ask_question_tool(
    *,
    unattended_mode: bool,
    channel_name: str,
    prompt_mode: str,
    enable_structured_clarify: bool,
) -> bool:
    """Return True when structured HITL clarification is safe and product-appropriate."""
    if not enable_structured_clarify:
        return False
    if unattended_mode:
        return False
    if prompt_mode == "search":
        return False
    from myrm_agent_harness.agent.security.channel_presets import (
        ChannelType,
        resolve_channel_type,
    )

    return resolve_channel_type(channel_name) == ChannelType.WEB_CHAT


def _configured_media_api_key(api_key: str | None) -> bool:
    return bool((api_key or "").strip())


# Personal settings keep the gateway block camelCase like the rest of their JSON; the agent's saved config and
# ``ToolGatewayConfig`` use these snake_case names.
_GATEWAY_KEY_ALIASES = {"useGateway": "use_gateway", "gatewayUrl": "gateway_url", "authToken": "auth_token"}


def _gateway_settings(gateway_config: dict[str, object]) -> dict[str, object]:
    """The saved gateway settings (either key style) under the snake_case names ``ToolGatewayConfig`` is built from."""
    return {_GATEWAY_KEY_ALIASES.get(key, key): value for key, value in gateway_config.items()}


def _media_gateway_configured(gateway_config: dict[str, object] | None) -> bool:
    if not gateway_config:
        return False
    settings = _gateway_settings(gateway_config)
    if not settings.get("use_gateway"):
        return False
    auth_token = settings.get("auth_token")
    gateway_url = settings.get("gateway_url")
    return bool(auth_token and str(auth_token).strip() and gateway_url and str(gateway_url).strip())


def _is_media_credential_configured(
    api_key: str | None,
    gateway_config: dict[str, object] | None,
) -> bool:
    return _configured_media_api_key(api_key) or _media_gateway_configured(gateway_config)


def _video_generation_credential_configured(params: VideoGenerationParams) -> bool:
    # Video generation has no gateway route, so only an own provider key makes the tool available.
    if _configured_media_api_key(params.api_key):
        return True
    return any(
        _configured_media_api_key(str(fb.get("api_key")) if fb.get("api_key") is not None else None)
        for fb in params.fallback_providers
        if isinstance(fb, dict)
    )


def _media_api_key(api_key: str | None) -> SecretStr | None:
    """The saved API key as the secret the engine configs hold, so it never reaches a log line."""
    return None if api_key is None else SecretStr(api_key)


def _media_gateway(gateway_config: dict[str, object] | None) -> ToolGatewayConfig | None:
    """The saved tool gateway settings (either key style) as the config the engines route through."""
    return None if gateway_config is None else ToolGatewayConfig.model_validate(_gateway_settings(gateway_config))


def _select_image_constraints(model_name: str) -> ImageConstraints | None:
    """Select optimal ImageConstraints based on model family.

    Returns None to use defaults (Claude constraints).
    """
    from myrm_agent_harness.toolkits.computer_use.types import (
        CLAUDE_OPUS_47_IMAGE_CONSTRAINTS,
        GPT4V_IMAGE_CONSTRAINTS,
    )

    model_lower = model_name.lower()

    if any(k in model_lower for k in ("gpt-4", "gpt4", "o1", "o3", "o4")):
        return GPT4V_IMAGE_CONSTRAINTS

    if "opus-4" in model_lower or "claude-opus-4" in model_lower:
        return CLAUDE_OPUS_47_IMAGE_CONSTRAINTS

    return None


def _build_download_config(workspace_root: str, security: SecurityConfig) -> DownloadConfig:
    """Download support of a chat's browser.

    Files land under the workspace the agent already works in. The sandboxed agent can write that workspace, so the
    resolved workspace root is the root the storage trusts: nothing below it is followed through a link. Nobody can be
    asked about a download a page starts, so the permission policy decides beforehand: a page may save a file on its
    own only where the agent may download without asking (ALLOW); ASK and DENY refuse it, and the agent can still
    request the file with ``download_url``.
    """
    from myrm_agent_harness.agent.security.engine import evaluate_tool_call
    from myrm_agent_harness.agent.security.types import PermissionAction
    from myrm_agent_harness.core.artifacts.paths import resolve_workspace_downloads_dir
    from myrm_agent_harness.core.security.tool_registry import resolve_permission_type
    from myrm_agent_harness.toolkits.browser.session import DownloadConfig

    def admit(address: str) -> bool:
        tool_input: dict[str, object] = {"action": "download_url", "value": address}
        action, _ = evaluate_tool_call(
            resolve_permission_type(_BROWSER_MANAGE_TOOL, tool_input),
            tool_input,
            security,
            workspace_root=workspace_root,
            tool_name=_BROWSER_MANAGE_TOOL,
        )
        return action == PermissionAction.ALLOW

    root = Path(workspace_root).expanduser().resolve()
    return DownloadConfig(downloads_dir=resolve_workspace_downloads_dir(root), confined_to=root, admit_page_started=admit)


def _build_script_step_policy(
    workspace_root: str, security: SecurityConfig
) -> Callable[[str, dict[str, object]], PermissionAction]:
    """The permission each step of a browser script is judged under: the one its standalone tool gets for the same call.

    The script is one tool call and the gate judges it once, so without this a step would run under no permission of
    its own: a fill, an upload or a JavaScript evaluation that the policy refuses for the standalone tool would still
    run inside the script. Judging every step by the same rules, profile and workspace keeps the two paths the same.
    """
    from myrm_agent_harness.agent.security.engine import evaluate_tool_call
    from myrm_agent_harness.core.security.tool_registry import resolve_permission_type

    def judge(tool_name: str, tool_input: dict[str, object]) -> PermissionAction:
        action, _ = evaluate_tool_call(
            resolve_permission_type(tool_name, tool_input),
            tool_input,
            security,
            workspace_root=workspace_root,
            tool_name=tool_name,
        )
        return action

    return judge
