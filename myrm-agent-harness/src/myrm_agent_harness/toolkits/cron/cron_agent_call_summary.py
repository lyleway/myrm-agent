"""The one-line summary of an update, remove or run of a scheduled task, for the approval card that asks a person.

[INPUT]
- toolkits.cron.manager_port::CronManagerPort (POS: the manager operations the cron agent tools call; ``get_job`` reads the task's name)
- utils.call_summary::CallSummary (POS: the summary contract a tool declares)

[OUTPUT]
- summarize_job_call: the bilingual summary of an update, remove or run of one task; None for any other action and for a task that is not there
- display_job_name: a task's name made safe to quote in a sentence

[POS]
The implementation half of the ``cron_manage_tool`` summary declaration. The approval stage reads it before a person is asked,
so it only looks a task up and never changes one.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Final

from myrm_agent_harness.utils.call_summary import CallSummary

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.cron.manager_port import CronManagerPort

# A longer name is cut, so the card stays one line.
JOB_NAME_MAX_CHARS: Final = 60
# A quote mark in the name would end the quoted name early, and a character that a chat card reads as syntax would restyle
# the card or ping people. Each one becomes a full-width look-alike, which a reader sees as the same character. A name can
# come from a model or from a page it read, so it is never trusted as plain text.
_SENTENCE_SAFE: Final = str.maketrans(
    {
        **dict.fromkeys('"“”「」『』', "'"),
        **dict(zip("\\*_`~[]<>|@", "＼＊＿｀～［］＜＞｜＠", strict=True)),
    }
)


def display_job_name(name: str, job_id: str) -> str:
    """The name as it reads inside a sentence: whitespace folded, control characters dropped, quotes and chat markup replaced,
    length capped.

    Invisible format characters (bidirectional controls and the like) stay: the card escapes them, so a reviewer sees them.
    A name that is empty once cleaned reads as the task's id.
    """
    folded = " ".join(name.split())
    printable = "".join(ch for ch in folded if unicodedata.category(ch) != "Cc")
    cleaned = printable.translate(_SENTENCE_SAFE)
    if not cleaned:
        return job_id
    if len(cleaned) > JOB_NAME_MAX_CHARS:
        return cleaned[: JOB_NAME_MAX_CHARS - 1] + "…"
    return cleaned


def _update_summary(name: str) -> CallSummary:
    return CallSummary(en=f'Update scheduled task "{name}"', zh=f"修改定时任务「{name}」")


def _run_summary(name: str) -> CallSummary:
    return CallSummary(en=f'Run scheduled task "{name}" now', zh=f"立即运行定时任务「{name}」")


def _remove_summary(name: str) -> CallSummary:
    return CallSummary(
        en=f'Delete scheduled task "{name}", with its run records and monitor baseline',
        zh=f"删除定时任务「{name}」，连带删除其运行记录与监视基线",
    )


_SENTENCES: Final[Mapping[str, Callable[[str], CallSummary]]] = {
    "update": _update_summary,
    "run": _run_summary,
    "remove": _remove_summary,
}


async def summarize_job_call(manager: CronManagerPort, tool_input: Mapping[str, object]) -> CallSummary | None:
    """The summary of the call's task. The action and the id are matched exactly: neither is trimmed nor normalised."""
    action = tool_input.get("action")
    job_id = tool_input.get("job_id")
    if not isinstance(action, str) or action not in _SENTENCES or not isinstance(job_id, str) or not job_id:
        return None
    job = await manager.get_job(job_id)
    if job is None:
        return None
    return _SENTENCES[action](display_job_name(job.name, job.id))
