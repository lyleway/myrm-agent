"""Direct delegation: one external-agent turn streamed to the frontend as SSE events.

[INPUT]
- myrm_agent_harness.api::AgentEventType (POS: 前端 SSE 事件类型), on_token_cancelled (POS: 令牌取消时从外部终止阻塞的流), redact_sensitive_text (POS: 写日志前的凭证脱敏)
- myrm_agent_harness.api.delegation::HISTORY_RELAYED_STATUS, HistoryProvider (POS: 交给新会话的对话更早消息：状态名与提供者)
- myrm_agent_harness.toolkits.acp.types (POS: 外部 Agent 委托协议：运行时事件、错误码、委托池)
- myrm_agent_harness.toolkits.acp.drivers::driver_for (POS: 外部 Agent 的契约；API Key 模式读取的环境变量名)
- myrm_agent_harness.toolkits.acp.mcp_servers::MEMORY_SERVER_NAME (POS: 宿主交给外部 Agent 的 MCP 服务器：记忆服务器的名字)
- app.services.external_agents.delegation.errors::delegate_error_event (POS: 直连委托失败的用户指引)
- app.services.external_agents.memory_grants::memory_connected (POS: 外部 Agent 的只读记忆凭据，及它有没有连上记忆)

[OUTPUT]
- stream_direct_delegate: harness RuntimeEvent 流 → 前端 SSE 事件流

[POS]
绕过 LangChain Agent 的外部 Agent 直连路由的事件翻译层。每次外部工具调用是一个带 tool_call_id 的独立步骤
（开始与结果落在同一步）；子 Agent 做的工具调用带 parent_step_key 指向启动它的那次调用，前端把它们收在那一步之下。
状态步骤的措辞由前端按当前语言给出，这里只带 CLI 自己给的内容（已运行时长、CLI 的警告原文）；
会话没有被续接、对话更早的消息交给了开了新会话的外部 Agent、图片没有直接交给外部 Agent、额外文件夹没有交到外部 Agent 手里、记忆没有交到外部 Agent 手里（它不支持，或宿主给了它却始终没连上）、
回合在中途结束（停在轮数上限、输出被截断、Agent 拒绝继续），都是只有标题的已完成步骤；一次写入未经宿主审批就完成了，是只有标题的警告步骤（回合照常进行）。停止（令牌取消）经 pool.cancel
终止外部进程，外部 Agent 静默时同样即时生效。失败时：用户能自己处置的（未登录、未安装、超时）给带处置步骤的
错误事件（API Key 被拒时点名该 Agent 读取的环境变量），CLI 的原话改记 WARNING 日志（脱敏并截断）；其余保持 CLI 的原话。
"""

from __future__ import annotations

import logging
from contextlib import aclosing
from enum import StrEnum
from typing import TYPE_CHECKING, TypeAlias

from myrm_agent_harness.api import AgentEventType, on_token_cancelled, redact_sensitive_text
from myrm_agent_harness.api.delegation import HISTORY_RELAYED_STATUS
from myrm_agent_harness.toolkits.acp.drivers import driver_for
from myrm_agent_harness.toolkits.acp.mcp_servers import MEMORY_SERVER_NAME
from myrm_agent_harness.toolkits.acp.status_updates import (
    IMAGES_NOT_SENT_STATUS,
    MCP_NOT_ATTACHED_STATUS,
    ROOTS_NOT_ATTACHED_STATUS,
    UNAPPROVED_WRITE_STATUS,
    ContinuityStatus,
    StopReason,
)
from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode, RuntimeEventType

from app.services.external_agents.delegation.errors import delegate_error_event
from app.services.external_agents.memory_grants import memory_connected

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping, Sequence

    from myrm_agent_harness.api.delegation import HistoryProvider
    from myrm_agent_harness.toolkits.acp.types import DelegationPool, PermissionBroker, RuntimeEvent
    from myrm_agent_harness.utils import CancellationToken

logger = logging.getLogger(__name__)

SseEvent: TypeAlias = dict[str, object]

# A failed tool call shows the start of the text it failed with, not the whole output.
_MAX_TOOL_ERROR_CHARS = 300
# The CLI's own words of a failure the user is given steps for instead; logged, so only their start is kept.
_MAX_LOGGED_FAILURE_CHARS = 500

# Statuses whose message the CLI itself supplies and the user can read as is: how long a silent turn has run, and
# the CLI's own warning. Every other status (``starting``, ...) is only the step's running state.
_STATUSES_WITH_BODY = frozenset({"working", "warning"})

# Said of an agent that was handed the user's memory and never connected to it: only the server it connects to can
# see that, so it is checked when the turn ends.
_MEMORY_NOT_CONNECTED = "mcp_not_connected"


def roots_not_attached(event: Mapping[str, object]) -> bool:
    """Whether ``event`` is the step saying the agent was not given the extra folders of its turn."""
    step_key = event.get("step_key")
    return isinstance(step_key, str) and step_key.endswith(f"_{ROOTS_NOT_ATTACHED_STATUS}")


class _Outcome(StrEnum):
    """How a delegated turn ended, as far as the stream could tell."""

    COMPLETED = "completed"
    TURN_LIMIT = "turn_limit"
    FAILED = "failed"
    CANCELLED = "cancelled"


def _parent_call(data: Mapping[str, object]) -> str:
    """The call that started the sub-agent a tool event belongs to; empty for a tool event of the lead agent.

    A call is never its own parent: the step tree hangs a step under its parent only, so a step that named itself
    would have no place in it and vanish from the turn.
    """
    parent = data.get("parent_tool_call_id")
    return parent if isinstance(parent, str) and parent != data.get("tool_call_id") else ""


def _token_count(value: object) -> int:
    """Usage payload values are loosely typed; anything that is not a plain number counts as 0."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return int(value)


class _TurnTranslator:
    """Turns the RuntimeEvents of one delegated turn into frontend events.

    Remembers what later events need: the line of every tool call that has started (its result updates the same
    step) and how the turn ended.
    """

    def __init__(self, agent_name: str, auth_mode: str, locale: str, api_key_env: tuple[str, ...] = ()) -> None:
        self._agent = agent_name
        self._api_key_env = api_key_env
        self._auth_mode = auth_mode
        self._locale = locale
        self._source = f"delegate:{agent_name}"
        self._tool_lines: dict[str, str] = {}
        self.outcome = _Outcome.COMPLETED
        # True once the turn said the user's memory was not handed to the agent (the user is told once, there).
        self.memory_withheld = False

    def connecting(self) -> SseEvent:
        return self._status_step()

    def translate(self, event: RuntimeEvent) -> list[SseEvent]:
        data = event.data
        match event.type:
            case RuntimeEventType.TEXT_DELTA:
                content = data.get("content")
                return [{"type": AgentEventType.MESSAGE.value, "data": content}] if isinstance(content, str) else []
            case RuntimeEventType.REASONING_DELTA:
                content = data.get("content")
                if not isinstance(content, str):
                    return []
                return [
                    {
                        "type": AgentEventType.REASONING.value,
                        "data": {"content": content, "source": self._source},
                    }
                ]
            case RuntimeEventType.TOOL_START:
                return [self._tool_started(data)]
            case RuntimeEventType.TOOL_RESULT:
                return [self._tool_finished(data)]
            case RuntimeEventType.STATUS_UPDATE:
                return [self._status_update(data)]
            case RuntimeEventType.USAGE_UPDATE:
                return self._usage(data)
            case RuntimeEventType.ERROR:
                return self._error(data)
            case RuntimeEventType.DONE:
                return self._done(data)
            case _:
                return []

    def closing(self, *, memory_not_connected: bool = False) -> list[SseEvent]:
        """The final status line, what the turn has still to say, and the end of the message (a cancelled turn has none)."""
        end: SseEvent = {"type": AgentEventType.MESSAGE_END.value, "data": ""}
        unconnected = [self._notice(_MEMORY_NOT_CONNECTED)] if memory_not_connected else []
        match self.outcome:
            case _Outcome.TURN_LIMIT:
                return [self._status_step(state="completed"), self._notice("turn_limit"), *unconnected, end]
            case _Outcome.FAILED:
                return [self._status_step(state="error"), end]
            case _:
                return [self._status_step(state="completed"), *unconnected, end]

    def _status_step(self, text: str = "", *, state: str | None = None) -> SseEvent:
        """The delegation's status line. The frontend words its title; ``text`` is only what the CLI itself said."""
        event: SseEvent = {
            "type": AgentEventType.TASKS_STEPS.value,
            "step_key": f"delegation_{self._agent}_status",
            "tool_name": self._source,
            "data": [{"text": text}] if text else [],
        }
        if state:
            event["status"] = state
        return event

    def _notice(self, kind: str, *, state: str = "completed") -> SseEvent:
        """A step the UI words itself (title only): ``kind`` picks the sentence, ``state`` how the step is shown."""
        return {
            "type": AgentEventType.TASKS_STEPS.value,
            "step_key": f"delegation_{self._agent}_{kind}",
            "tool_name": self._source,
            "status": state,
            "data": [],
        }

    def _tool_step(
        self, call_id: str, line: str, *, parent_call_id: str = "", state: str | None = None, error: str | None = None
    ) -> SseEvent:
        # Every update resends the line and the parent: the frontend replaces a step's items and parent with whatever
        # the update carries. A step is told apart by its call id, so that is also what names its parent.
        event: SseEvent = {
            "type": AgentEventType.TASKS_STEPS.value,
            "step_key": f"delegation_{self._agent}_tool",
            "tool_name": self._source,
            "data": [{"text": line}],
        }
        if call_id:
            event["tool_call_id"] = call_id
        if parent_call_id:
            event["parent_step_key"] = parent_call_id
        if state:
            event["status"] = state
        if error:
            event["error"] = error
        return event

    def _tool_started(self, data: Mapping[str, object]) -> SseEvent:
        summary = data.get("summary")
        line = f"{self._agent}: {data.get('tool_name') or 'unknown'}" + (f" — {summary}" if summary else "")
        call_id = str(data.get("tool_call_id") or "")
        self._tool_lines[call_id] = line
        return self._tool_step(call_id, line, parent_call_id=_parent_call(data))

    def _tool_finished(self, data: Mapping[str, object]) -> SseEvent:
        call_id = str(data.get("tool_call_id") or "")
        output = data.get("output")
        text = output.strip() if isinstance(output, str) else ""
        line = self._tool_lines.pop(call_id, None)
        if line is None:
            # A result with no start (a file change some CLIs report only once it is done) describes itself.
            line = f"{self._agent}: tool" + (f" — {text.splitlines()[0]}" if text else "")
        parent_call_id = _parent_call(data)
        if data.get("is_error"):
            return self._tool_step(
                call_id, line, parent_call_id=parent_call_id, state="error", error=text[:_MAX_TOOL_ERROR_CHARS]
            )
        return self._tool_step(call_id, line, parent_call_id=parent_call_id, state="completed")

    def _status_update(self, data: Mapping[str, object]) -> SseEvent:
        status = str(data.get("status", ""))
        continuity = ContinuityStatus.of(status)
        if continuity is not None:
            return self._notice(continuity)
        if status in (IMAGES_NOT_SENT_STATUS, ROOTS_NOT_ATTACHED_STATUS, HISTORY_RELAYED_STATUS):
            return self._notice(status)
        if status == UNAPPROVED_WRITE_STATUS:
            # A write the host never approved happened anyway: the user is told in a warning, and the turn goes on.
            return self._notice(status, state="warning")
        if status == MCP_NOT_ATTACHED_STATUS:
            # The sentence is about the user's memory, so only the memory server being withheld is worth saying.
            servers = data.get("servers")
            if isinstance(servers, list) and MEMORY_SERVER_NAME in servers:
                self.memory_withheld = True
                return self._notice(status)
            return self._status_step()
        message = data.get("message")
        if status in _STATUSES_WITH_BODY and isinstance(message, str):
            return self._status_step(message)
        return self._status_step()

    def _done(self, data: Mapping[str, object]) -> list[SseEvent]:
        """A turn the agent ended before it finished says so; one that finished, or that the user stopped, does not."""
        reason = StopReason.of(data.get("stop_reason"))
        if reason is StopReason.MAX_TURN_REQUESTS:
            # The agent's own turn limit, with its work and session intact: reported once the turn closes.
            self.outcome = _Outcome.TURN_LIMIT
            return []
        kind = reason.notice if reason is not None else None
        return [self._notice(kind)] if kind is not None else []

    def _usage(self, data: Mapping[str, object]) -> list[SseEvent]:
        input_tokens = _token_count(data.get("input_tokens"))
        output_tokens = _token_count(data.get("output_tokens"))
        total_tokens = input_tokens + output_tokens
        if total_tokens <= 0:
            return []
        return [
            {
                "type": AgentEventType.TOKEN_USAGE.value,
                "data": {
                    "source": self._source,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": total_tokens,
                    # Subscription runs on the user's own plan → no metered API cost.
                    "auth_mode": self._auth_mode,
                    "billable": self._auth_mode == "api_key",
                },
            }
        ]

    def _error(self, data: Mapping[str, object]) -> list[SseEvent]:
        error = data.get("error")
        code = getattr(error, "code", None)
        if code is AcpErrorCode.CANCELLED:
            self.outcome = _Outcome.CANCELLED
            return []
        self.outcome = _Outcome.FAILED
        if isinstance(error, AcpError):
            guidance = delegate_error_event(
                self._agent, error, auth_mode=self._auth_mode, locale=self._locale, api_key_env=self._api_key_env
            )
            if guidance is not None:
                # The user is given steps instead of the CLI's words; keep the words for whoever debugs it.
                logger.warning(
                    "external_agent_failure agent=%s code=%s detail=%s",
                    self._agent,
                    error.code.value,
                    redact_sensitive_text(error.message)[:_MAX_LOGGED_FAILURE_CHARS],
                )
                return [guidance]
        message = getattr(error, "message", str(error)) if error else "Unknown error"
        return [{"type": AgentEventType.ERROR.value, "data": message}]


async def stream_direct_delegate(
    pool: DelegationPool,
    agent_name: str,
    prompt: str,
    *,
    session_id: str,
    workspace: str,
    roots: Sequence[str] = (),
    images: list[str] | None = None,
    permissions: PermissionBroker | None = None,
    history: HistoryProvider | None = None,
    cancel_token: CancellationToken | None = None,
    locale: str = "en",
) -> AsyncGenerator[SseEvent]:
    """Run one turn of ``agent_name`` on ``pool`` in ``workspace`` and stream it as frontend events.

    ``roots`` are the absolute folders beside ``workspace`` the agent may work in on this turn; an agent that cannot
    be given them runs in ``workspace`` alone and the turn says so.
    ``images`` are the local files of the images attached to ``prompt``, for a CLI that takes them natively.
    ``permissions`` is who decides when the agent asks to do something (see ``ChatPermissionBroker``); without it the
    agent is refused everything but reading.
    ``history`` supplies the earlier messages of the conversation; the runtime asks for them only when the agent starts
    a session fresh, and says so with a notice when it hands them over.

    Closing the stream (a client that went away) closes the turn, which stops the external process. A tripped
    ``cancel_token`` does the same even while the external agent is silent, and ends the stream with a
    ``CANCELLED`` event.
    """
    config = pool.get_config(agent_name)
    profile = driver_for(config.command or agent_name) if config else None
    turn = _TurnTranslator(
        agent_name,
        config.auth_mode if config else "subscription",
        locale,
        api_key_env=profile.api_key_env if profile else (),
    )
    yield turn.connecting()

    async with (
        aclosing(
            pool.run_turn(
                agent_name,
                prompt,
                session_id=session_id,
                workspace=workspace,
                roots=roots or None,
                images=images or None,
                permissions=permissions,
                history=history,
            )
        ) as events,
        on_token_cancelled(cancel_token, lambda: pool.cancel(agent_name, session_id)),
    ):
        async for event in events:
            if cancel_token is not None and cancel_token.is_cancelled:
                await pool.cancel(agent_name, session_id)
                break
            for sse_event in turn.translate(event):
                yield sse_event
            if turn.outcome is _Outcome.CANCELLED:
                break

    if turn.outcome is _Outcome.CANCELLED or (cancel_token is not None and cancel_token.is_cancelled):
        yield {"type": AgentEventType.CANCELLED.value}
        return
    # A failed turn shows its own error, and a turn that already said the memory was withheld has said it. Only an agent
    # that was handed the memory and never connected is reported here; the short wait is paid by that agent alone.
    memory_not_connected = (
        turn.outcome is not _Outcome.FAILED and not turn.memory_withheld and await memory_connected(config) is False
    )
    for sse_event in turn.closing(memory_not_connected=memory_not_connected):
        yield sse_event
