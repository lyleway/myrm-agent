"""The earlier messages of a chat, handed to an external agent that starts its conversation without them.

[INPUT]
- langchain_core.messages::AIMessage, HumanMessage (POS: 聊天历史的消息类型)
- myrm_agent_harness.api.delegation::BriefTurn, HistoryProvider (POS: 交给新会话的对话更早消息：条目与提供者)
- app.services.external_agents.cli_session_store::chat_lineage_holds_session (POS: 聊天或它所分叉自的聊天是否已有该 Agent 的会话)

[OUTPUT]
- brief_turns: the messages worth handing over, as plain text by role
- relay_history: the provider the runtime asks when it starts a session fresh, given the user's agreement to share the chat with an agent new to it (None: this turn has nothing to hand over)

[POS]
直连委托的「上下文接力」在服务端的一半：harness 把更早的消息渲染成一条有界、脱敏、带随机标记的记录并只在会话从头开始时才问，
这里只决定交出哪些消息、什么时候允许交。只交文字：用户说的话与助手的最终回复。工具调用与输出、推理、自定义与系统消息、
图片不交——它们可能带凭据，对续上对话也没有帮助。
允许的条件是这个聊天或它所分叉自的聊天（任意一层）已经与这个 Agent 有过会话：同一个 Agent 重新开始（会话过期、换了工作文件夹、
进程重启后它不认得）或分叉出来的聊天继续用它，数据没有流向新的地方。聊天里从没和它说过话的 Agent 什么也拿不到：把对话交给一个新的
外部 Agent 是数据的新去向，须用户明确同意（用户在聊天界面确认后，请求带 `external_history`，这里以 `consented` 放行）。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from myrm_agent_harness.api.delegation import BriefTurn

from app.services.external_agents.cli_session_store import chat_lineage_holds_session

if TYPE_CHECKING:
    from collections.abc import Sequence

    from myrm_agent_harness.api.delegation import HistoryProvider

logger = logging.getLogger(__name__)


def _text_of(content: object) -> str:
    """The words of a message: its plain text, or the text blocks of a multimodal one (images carry none)."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    texts: list[str] = []
    for block in content:
        if isinstance(block, str):
            texts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                texts.append(text)
    return "\n".join(texts)


def brief_turns(messages: Sequence[object]) -> list[BriefTurn]:
    """The user's messages and the assistant's replies of ``messages``, oldest first, as plain text.

    Anything else a history holds is left out: tool calls and their output, system messages, the custom messages an
    extension injects, and rows that are not messages at all.
    """
    from langchain_core.messages import AIMessage, HumanMessage

    turns: list[BriefTurn] = []
    for message in messages:
        role: Literal["user", "assistant"]
        if isinstance(message, HumanMessage) and not message.additional_kwargs.get("is_custom_message"):
            role = "user"
        elif isinstance(message, AIMessage):
            role = "assistant"
        else:
            continue
        if text := _text_of(message.content).strip():
            turns.append(BriefTurn(role, text))
    return turns


def relay_history(
    messages: Sequence[object], *, chat_id: str | None, agent_name: str, consented: bool = False
) -> HistoryProvider | None:
    """What the runtime asks for the chat's earlier messages when ``agent_name`` starts a session fresh.

    ``None`` when there is nothing to hand over. ``consented`` is the user's agreement to hand them to an agent the
    chat never talked to. The provider is asked only for a fresh session, so the lineage check below costs nothing on
    the turns that continue one.
    """
    if not chat_id or not messages:
        return None

    async def provider() -> list[BriefTurn]:
        if not consented and not await chat_lineage_holds_session(chat_id, agent_name):
            logger.info("history_relay_withheld agent=%s reason=agent_new_to_chat", agent_name)
            return []
        return brief_turns(messages)

    return provider
