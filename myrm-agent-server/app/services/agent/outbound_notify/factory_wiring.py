"""GeneralAgent factory wiring for channel_notify_tool.

[INPUT]
- .sender::create_notification_sender (POS: build sender from notify_targets)
- .channel_notify_tool::create_channel_notify_tool (POS: LangChain adapter factory)

[OUTPUT]
- append_channel_notify_tool(): Append tool to Turn1 tools when usable targets exist; returns the destination count (0 = not loaded).

[POS]
Single SSOT for `general_agent/factory/` and integration tests — avoids duplicated wiring logic.
"""

from __future__ import annotations


def append_channel_notify_tool(
    notify_targets: tuple[dict[str, str], ...],
    tools: list[object],
    *,
    allowed_roots: tuple[str, ...] = (),
    agent_id: str | None = None,
    unattended_mode: bool = False,
) -> int:
    """Append channel_notify_tool when notify_targets are configured.

    Returns the number of destinations the tool offers when it was appended, else 0.
    """
    if not notify_targets:
        return 0

    from .channel_notify_tool import create_channel_notify_tool
    from .sender import create_notification_sender

    sender_result = create_notification_sender(notify_targets)
    if sender_result is None:
        return 0

    sender, notify_config = sender_result
    tools.append(
        create_channel_notify_tool(
            sender,
            notify_config,
            allowed_roots=allowed_roots,
            agent_id=agent_id,
            unattended_mode=unattended_mode,
        )
    )
    return len(notify_config.destinations)
