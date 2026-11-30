"""The line a task shows while it waits for another task to release the working folder they share.

[INPUT]
- app.services.kanban.task_runner.agent_run::KANBAN_CHANNEL (POS: the channel kanban runs are made under)
- app.core.agent.tool_description_locale::resolve_agent_params_locale (POS: the user's language for a channel)
- app.core.channel_bridge.config_loader::load_user_configs (POS: the personal settings holding that language)

[OUTPUT]
- wait_note: the waiting sentence in the user's language

[POS]
Shown as the progress note of a task that queues behind another one on a shared working folder; English when the
user's language cannot be read, since a note must never be the reason a task does not run.
"""

from __future__ import annotations

from app.services.kanban.task_runner.agent_run import KANBAN_CHANNEL

_WAIT_NOTE_EN = "Waiting for another task to finish using this working directory…"
_WAIT_NOTE_ZH = "正在等待其他任务释放此工作目录…"


async def wait_note() -> str:
    """Pick a locale-appropriate wait note for the blocked task."""
    try:
        from app.core.agent.tool_description_locale import resolve_agent_params_locale
        from app.core.channel_bridge.config_loader import load_user_configs

        user_cfgs = await load_user_configs()
        locale = resolve_agent_params_locale(
            personal_settings=user_cfgs.personal_settings_dict or {},
            channel=KANBAN_CHANNEL,
        )
    except Exception:
        locale = "en"
    return _WAIT_NOTE_ZH if locale.startswith("zh") else _WAIT_NOTE_EN
