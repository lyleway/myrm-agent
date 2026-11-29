"""直连委托的失败指引：外部 Agent 几类用户可以自己处置的失败，翻译成带处置步骤的错误事件。

[INPUT]
- myrm_agent_harness.api::AgentEventType (POS: 前端 SSE 事件类型)
- myrm_agent_harness.toolkits.acp.types::AcpError, AcpErrorCode (POS: 外部 Agent 委托协议：运行时事件、错误码、委托池)
- app.services.external_agents.delegation.gate::DenialCause (POS: 用户发起的回合被安全策略拒绝的拒因)

[OUTPUT]
- delegate_error_event: 未登录 / API Key 被拒 / 未安装 / 超时 / 限流 → 带 diagnostic_result 与 recovery_actions 的错误事件（API Key 被拒时点名该 Agent 读取的环境变量；限流时保留 CLI 的原话）；其余失败返回 None
- guidance_kind, SIGN_IN_KINDS, NOT_INSTALLED_KIND: 读回一个指引事件的种类（不在事件里的错误返回 None），以及不需要重试、要用户去登录或安装的种类
- agent_unavailable_event: 用户指定的外部 Agent 不在可用后端中 → 同形状的错误事件
- delegate_denied_event: 安全策略不允许委托给外部 Agent → 按拒因给出不同处置步骤的错误事件（策略拒绝指向「设置 → 安全策略」；会话预设要切换预设；远程连接不给设置入口）
- delegate_failed_event: 直连委托在到达 CLI 的结果之前就出了意外 → 同形状的错误事件

[POS]
外部 Agent 直连路径的失败文案层（Server 业务层，中英两套；其他语言回退英文，与 llm_errors 一致）。事件形状沿用
前端 ErrorStreamEvent 契约（`diagnostic_result.resolution_steps` 必须是数组），步骤文案只说用户要做什么，
不带异常名、路径或命令行；唯一点名的是 API Key 模式下该 Agent 读取的环境变量名（设置页「环境变量」里用户自己填的就是它）。
限流是例外地带着 CLI 的原话：它说明何时重置，改写会丢掉这个信息；下面的步骤再告诉用户可以等，也可以换一个 Agent 继续（换过去时会先问是否交出对话）。
其余失败（进程崩溃、CLI 自己报告的错误）保持 CLI 的原话，不在这里改写。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

from myrm_agent_harness.api import AgentEventType
from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode

from app.services.external_agents.delegation.gate import DenialCause

_Kind: TypeAlias = Literal[
    "auth_subscription",
    "auth_api_key",
    "not_installed",
    "timeout",
    "rate_limited",
    "unavailable",
    "denied",
    "denied_session_preset",
    "denied_remote",
    "failed",
]

_ERROR_TYPE_PREFIX: Final = "external_agent_"

# The kinds a retry cannot cure: the agent is not signed in (or its key is refused), or not installed.
SIGN_IN_KINDS: Final[frozenset[str]] = frozenset({"auth_subscription", "auth_api_key"})
NOT_INSTALLED_KIND: Final = "not_installed"

# The guidance of a refusal follows what the user can change: the policy in Settings, the chat's own preset, or nothing.
_DENIED_KIND: Final[dict[DenialCause, _Kind]] = {
    DenialCause.POLICY: "denied",
    DenialCause.SESSION_PRESET: "denied_session_preset",
    DenialCause.REMOTE: "denied_remote",
}

# 外部 Agent 的登录 / 安装 / API Key 都在「设置 → 开发者 → 外部 Agent」；是否允许委托在「设置 → 安全策略」。
_DEVELOPER_SETTINGS: Final = "/settings/developer"
_SECURITY_SETTINGS: Final = "/settings/security"


@dataclass(frozen=True, slots=True)
class _Action:
    """The button under the error that opens the settings page where the user fixes it."""

    id: str
    label: str
    url: str


@dataclass(frozen=True, slots=True)
class _Guidance:
    message: str
    steps: tuple[str, ...]
    action: _Action | None
    # Used instead of ``steps`` when the environment variables the agent reads its key from are known (``{names}``).
    steps_naming_env: tuple[str, ...] | None = None


_GUIDANCE: Final[dict[str, dict[_Kind, _Guidance]]] = {
    "en": {
        "auth_subscription": _Guidance(
            "{agent} isn't signed in, or its sign-in has expired.",
            ("Open Settings → Developer → External Agents and sign in to {agent}.", "Then send your message again."),
            _Action("open_external_agents", "Open Settings", _DEVELOPER_SETTINGS),
        ),
        "auth_api_key": _Guidance(
            "The API key for {agent} was rejected.",
            ("Check the API key under Settings → Developer → External Agents.", "Then send your message again."),
            _Action("open_external_agents", "Open Settings", _DEVELOPER_SETTINGS),
            (
                "Check {names} under Settings → Developer → External Agents → Environment variables.",
                "Then send your message again.",
            ),
        ),
        "not_installed": _Guidance(
            "{agent} isn't installed on this computer.",
            ("Install {agent} under Settings → Developer → External Agents.", "Then send your message again."),
            _Action("install_external_agent", "Install in Settings", _DEVELOPER_SETTINGS),
        ),
        "timeout": _Guidance(
            "{agent} took too long and was stopped.",
            ("Split the task into smaller steps and send it again.",),
            None,
        ),
        "rate_limited": _Guidance(
            "{agent} has reached a usage limit: {detail}",
            (
                "Wait until the limit resets, then send your message again.",
                "Or pick another agent under “Direct to External Agent” in this chat's agent settings and send it "
                "again. You'll be asked before that agent is given this conversation.",
            ),
            None,
        ),
        "unavailable": _Guidance(
            "{agent} isn't available right now.",
            ("Check that {agent} is installed and enabled under Settings → Developer → External Agents.",),
            _Action("open_external_agents", "Open Settings", _DEVELOPER_SETTINGS),
        ),
        "denied": _Guidance(
            "Your security policy doesn't allow sending this to {agent}.",
            (
                "Open Settings → Security Policy and allow the “External CLI agent” permission.",
                "Then send your message again.",
            ),
            _Action("open_security_settings", "Open Settings", _SECURITY_SETTINGS),
        ),
        "denied_session_preset": _Guidance(
            "This chat's security preset doesn't allow sending this to {agent}.",
            (
                "Switch this chat's Security Preset to Manual Approval or Auto-Approve Edits.",
                "Then send your message again.",
            ),
            None,
        ),
        "denied_remote": _Guidance(
            "Remote connections can't send this to {agent}.",
            ("Use Myrm on the computer where {agent} is installed.",),
            None,
        ),
        "failed": _Guidance(
            "{agent} stopped unexpectedly.",
            (
                "Send your message again.",
                "If it keeps happening, check that {agent} still works under Settings → Developer → External Agents.",
            ),
            _Action("open_external_agents", "Open Settings", _DEVELOPER_SETTINGS),
        ),
    },
    "zh": {
        "auth_subscription": _Guidance(
            "{agent} 尚未登录，或登录已过期。",
            ("前往「设置 → 开发者 → 外部 Agent」登录 {agent}。", "登录后重新发送消息。"),
            _Action("open_external_agents", "打开设置", _DEVELOPER_SETTINGS),
        ),
        "auth_api_key": _Guidance(
            "{agent} 的 API Key 被拒绝。",
            ("在「设置 → 开发者 → 外部 Agent」中检查 API Key。", "修改后重新发送消息。"),
            _Action("open_external_agents", "打开设置", _DEVELOPER_SETTINGS),
            ("在「设置 → 开发者 → 外部 Agent → 环境变量」中检查 {names}。", "修改后重新发送消息。"),
        ),
        "not_installed": _Guidance(
            "这台电脑上没有安装 {agent}。",
            ("在「设置 → 开发者 → 外部 Agent」中安装 {agent}。", "安装后重新发送消息。"),
            _Action("install_external_agent", "前往安装", _DEVELOPER_SETTINGS),
        ),
        "timeout": _Guidance(
            "{agent} 运行时间过长，已被停止。",
            ("把任务拆成更小的步骤后重新发送。",),
            None,
        ),
        "rate_limited": _Guidance(
            "{agent} 已达到使用限额：{detail}",
            (
                "等限额重置后重新发送消息。",
                "也可以在本对话的 Agent 设置里把「直连外部 Agent」换成另一个再发送，把对话交给它之前会先征得你的同意。",
            ),
            None,
        ),
        "unavailable": _Guidance(
            "{agent} 当前不可用。",
            ("在「设置 → 开发者 → 外部 Agent」中确认 {agent} 已安装并启用。",),
            _Action("open_external_agents", "打开设置", _DEVELOPER_SETTINGS),
        ),
        "denied": _Guidance(
            "安全策略不允许把这条消息交给 {agent} 处理。",
            ("前往「设置 → 安全策略」，允许「外部 CLI 智能体」权限。", "修改后重新发送消息。"),
            _Action("open_security_settings", "打开设置", _SECURITY_SETTINGS),
        ),
        "denied_session_preset": _Guidance(
            "当前对话的安全预设不允许把这条消息交给 {agent} 处理。",
            ("把本对话的「安全预设」切换为「手动审批」或「自动批准编辑」。", "切换后重新发送消息。"),
            None,
        ),
        "denied_remote": _Guidance(
            "远程连接不能把这条消息交给 {agent} 处理。",
            ("请在安装了 {agent} 的电脑上直接使用 Myrm。",),
            None,
        ),
        "failed": _Guidance(
            "{agent} 意外停止了。",
            ("请重新发送消息。", "如果反复出现，请在「设置 → 开发者 → 外部 Agent」中确认 {agent} 仍可正常使用。"),
            _Action("open_external_agents", "打开设置", _DEVELOPER_SETTINGS),
        ),
    },
}


def _language(locale: str) -> str:
    return "zh" if locale[:2].lower() == "zh" else "en"


def _kind_of(error: AcpError, auth_mode: str) -> _Kind | None:
    match error.code:
        case AcpErrorCode.AUTH_FAILED:
            return "auth_api_key" if auth_mode == "api_key" else "auth_subscription"
        case AcpErrorCode.BACKEND_NOT_FOUND:
            return "not_installed"
        case AcpErrorCode.TIMEOUT:
            return "timeout"
        case AcpErrorCode.RATE_LIMITED:
            return "rate_limited"
        case _:
            return None


def _guidance_event(
    kind: _Kind, agent: str, locale: str, api_key_env: tuple[str, ...] = (), detail: str = ""
) -> dict[str, object]:
    language = _language(locale)
    guidance = _GUIDANCE[language][kind]
    message = guidance.message.format(agent=agent, detail=detail)
    steps = guidance.steps_naming_env if api_key_env and guidance.steps_naming_env else guidance.steps
    names = " / ".join(api_key_env)
    event: dict[str, object] = {
        "type": AgentEventType.ERROR.value,
        "data": message,
        "diagnostic_result": {
            "error_type": f"{_ERROR_TYPE_PREFIX}{kind}",
            "user_message": message,
            "resolution_steps": [step.format(agent=agent, names=names) for step in steps],
            "locale": language,
        },
    }
    if guidance.action is not None:
        action = guidance.action
        event["recovery_actions"] = [{"id": action.id, "label": action.label, "url": action.url}]
    return event


def guidance_kind(event: Mapping[str, object]) -> str | None:
    """The kind of guidance an error event carries (``auth_subscription``, ``timeout``, ...); None for any other error."""
    diagnostic = event.get("diagnostic_result")
    error_type = diagnostic.get("error_type") if isinstance(diagnostic, dict) else None
    if isinstance(error_type, str) and error_type.startswith(_ERROR_TYPE_PREFIX):
        return error_type.removeprefix(_ERROR_TYPE_PREFIX)
    return None


def delegate_error_event(
    agent: str, error: AcpError, *, auth_mode: str, locale: str, api_key_env: tuple[str, ...] = ()
) -> dict[str, object] | None:
    """The error event telling the user what to do about ``error``, or None when the CLI's own words say it best.

    ``api_key_env`` are the environment variables ``agent`` reads its API key from; a rejected key names them. A
    limit keeps the agent's own words: they say when it resets.
    """
    kind = _kind_of(error, auth_mode)
    return _guidance_event(kind, agent, locale, api_key_env, error.message) if kind is not None else None


def agent_unavailable_event(agent: str, locale: str) -> dict[str, object]:
    """The error event for a forced external agent that is not among the available backends."""
    return _guidance_event("unavailable", agent, locale)


def delegate_denied_event(agent: str, locale: str, cause: DenialCause) -> dict[str, object]:
    """The error event for a forced external agent the security policy does not let the user delegate to.

    The steps follow ``cause``: only a policy refusal is sent to the settings; a preset is switched in the chat, and a
    remote connection has nothing to change from where it is.
    """
    return _guidance_event(_DENIED_KIND[cause], agent, locale)


def delegate_failed_event(agent: str, locale: str) -> dict[str, object]:
    """The error event for a forced delegation that broke before the CLI produced an answer or an error of its own."""
    return _guidance_event("failed", agent, locale)
