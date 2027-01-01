"""The approval-card summary of an update, remove or run of a scheduled task names that task and nothing else.

[INPUT]
- myrm_agent_harness.toolkits.cron.cron_agent_call_summary::JOB_NAME_MAX_CHARS, display_job_name, summarize_job_call (POS: the summary under test)
- myrm_agent_harness.toolkits.cron.cron_agent_tools::create_cron_tools (POS: declares the summary on the tool)
- myrm_agent_harness.toolkits.cron.types::Schedule, ScheduleKind (POS: the schedule of the tasks the cases create)
- myrm_agent_harness.utils.call_summary::CallSummary, call_summary_declaration (POS: the summary's shape and the declaration read back from the tool)
- tests.support.cron_manager_stack::ManagerStack, make_manager_stack (POS: a real manager over the in-memory store)

[OUTPUT]
Fails when an update, remove or run names the wrong task or none, when any other action or an unknown task gets a summary,
when a name reaches a sentence unsafely, or when the factory does not declare the summary on the tool.

[POS]
tests/toolkits/cron/test_cron_call_summary.py; the summary reads the task through the manager, so every case that reads a task
runs over the real manager.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.cron.cron_agent_call_summary import (
    JOB_NAME_MAX_CHARS,
    display_job_name,
    summarize_job_call,
)
from myrm_agent_harness.toolkits.cron.cron_agent_tools import create_cron_tools
from myrm_agent_harness.toolkits.cron.types import Schedule, ScheduleKind
from myrm_agent_harness.utils.call_summary import CallSummary, call_summary_declaration
from tests.support.cron_manager_stack import ManagerStack, make_manager_stack

EVERY_HOUR = Schedule(kind=ScheduleKind.INTERVAL, interval_ms=3_600_000)
DAILY = "Daily report"


@pytest.fixture
def stack() -> ManagerStack:
    return make_manager_stack()


@pytest.mark.parametrize(
    ("action", "summary"),
    [
        ("update", CallSummary(en='Update scheduled task "Daily report"', zh="修改定时任务「Daily report」")),
        ("run", CallSummary(en='Run scheduled task "Daily report" now', zh="立即运行定时任务「Daily report」")),
        (
            "remove",
            CallSummary(
                en='Delete scheduled task "Daily report", with its run records and monitor baseline',
                zh="删除定时任务「Daily report」，连带删除其运行记录与监视基线",
            ),
        ),
    ],
)
async def test_an_update_run_or_remove_names_the_task(stack: ManagerStack, action: str, summary: CallSummary) -> None:
    job = await stack.create(DAILY, EVERY_HOUR)

    assert await summarize_job_call(stack.manager, {"action": action, "job_id": job.id}) == summary


@pytest.mark.parametrize("action", ["add", "list", "pause", "resume", "blueprints"])
async def test_any_other_action_gets_no_summary(stack: ManagerStack, action: str) -> None:
    job = await stack.create(DAILY, EVERY_HOUR)

    assert await summarize_job_call(stack.manager, {"action": action, "job_id": job.id}) is None


async def test_a_task_that_is_not_there_gets_no_summary(stack: ManagerStack) -> None:
    assert await summarize_job_call(stack.manager, {"action": "remove", "job_id": "missing"}) is None


@pytest.mark.parametrize(
    "tool_input",
    [
        {"job_id": "j1"},
        {"action": "run"},
        {"action": "run", "job_id": ""},
        {"action": 1, "job_id": "j1"},
        {"action": "run", "job_id": 7},
    ],
    ids=["no-action", "no-id", "empty-id", "non-text-action", "non-text-id"],
)
async def test_a_call_without_a_usable_action_and_id_gets_no_summary(
    stack: ManagerStack, tool_input: dict[str, object]
) -> None:
    await stack.create(DAILY, EVERY_HOUR)

    assert await summarize_job_call(stack.manager, tool_input) is None


async def test_the_action_and_the_id_are_matched_exactly(stack: ManagerStack) -> None:
    job = await stack.create(DAILY, EVERY_HOUR)

    assert await summarize_job_call(stack.manager, {"action": " run", "job_id": job.id}) is None
    assert await summarize_job_call(stack.manager, {"action": "Run", "job_id": job.id}) is None
    assert await summarize_job_call(stack.manager, {"action": "run", "job_id": f" {job.id}"}) is None


async def test_the_factory_declares_the_summary_on_the_tool(stack: ManagerStack) -> None:
    job = await stack.create(DAILY, EVERY_HOUR)
    declaration = call_summary_declaration(create_cron_tools(stack.manager)[0])

    assert declaration is not None
    assert await declaration.summarize({"action": "run", "job_id": job.id}) == CallSummary(
        en='Run scheduled task "Daily report" now', zh="立即运行定时任务「Daily report」"
    )


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Daily   report\n\tnow", "Daily report now"),
        ('Say "hi" \u201cthere\u201d \u300cok\u300d', "Say 'hi' 'there' 'ok'"),
        ("a\x00b\x07c", "abc"),
        ("a\u202eb", "a\u202eb"),
        ("@all please", "＠all please"),
        ("*bold* _it_ `code` ~gone~", "＊bold＊ ＿it＿ ｀code｀ ～gone～"),
        ("[click](https://example.invalid)", "［click］(https://example.invalid)"),
        ("<!channel> <@U1>", "＜!channel＞ ＜＠U1＞"),
        ("a|b\\c", "a｜b＼c"),
    ],
    ids=[
        "folds-whitespace",
        "replaces-quote-marks",
        "drops-control-characters",
        "keeps-format-characters",
        "neutralises-mentions",
        "neutralises-emphasis-and-code",
        "neutralises-links",
        "neutralises-slack-syntax",
        "neutralises-table-and-escape-characters",
    ],
)
def test_a_name_reads_as_one_clean_line_in_a_sentence(name: str, shown: str) -> None:
    assert display_job_name(name, "j1") == shown


async def test_a_name_with_chat_syntax_reaches_the_sentence_as_plain_text(stack: ManagerStack) -> None:
    job = await stack.create("@all [go](https://example.invalid)", EVERY_HOUR)

    assert await summarize_job_call(stack.manager, {"action": "run", "job_id": job.id}) == CallSummary(
        en='Run scheduled task "＠all ［go］(https://example.invalid)" now',
        zh="立即运行定时任务「＠all ［go］(https://example.invalid)」",
    )


def test_a_name_empty_once_cleaned_reads_as_the_id() -> None:
    assert display_job_name(" \n\t", "j1") == "j1"
    assert display_job_name("\x00\x07", "j1") == "j1"


def test_a_long_name_is_cut_with_an_ellipsis_at_the_limit() -> None:
    assert display_job_name("x" * JOB_NAME_MAX_CHARS, "j1") == "x" * JOB_NAME_MAX_CHARS

    cut = display_job_name("x" * (JOB_NAME_MAX_CHARS + 1), "j1")

    assert cut == "x" * (JOB_NAME_MAX_CHARS - 1) + "\u2026"
    assert len(cut) == JOB_NAME_MAX_CHARS


def test_the_name_limit_is_sixty_characters() -> None:
    assert JOB_NAME_MAX_CHARS == 60
