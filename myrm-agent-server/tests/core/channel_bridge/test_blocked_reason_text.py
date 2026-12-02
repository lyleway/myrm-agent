"""A blocked task's reason in a notice: the server's own sentences are said in the task's language, other text is left as written."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.core.channel_bridge.blocked_reason_text import blocked_reason_in
from app.core.channel_bridge.btw_notifier import _format_notification
from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON

_SHARED_REASONS = json.loads(
    (Path(__file__).resolve().parents[4] / "shared" / "config" / "kanban_blocked_reasons.json").read_text(encoding="utf-8")
)
# The usage-limit wait resumes by itself, so its block gets no notice; the batch pause is a marker on tasks with no chat.
_NEVER_IN_A_NOTICE = {"usageLimit", "batchPause"}
_NOTIFIED_SENTENCES = [sentence for name, sentence in _SHARED_REASONS.items() if name not in _NEVER_IN_A_NOTICE]
_CHINESE_CHARACTER = re.compile("[\u4e00-\u9fff]")


@pytest.mark.parametrize("sentence", _NOTIFIED_SENTENCES)
def test_each_sentence_the_server_writes_to_a_block_that_gets_a_notice_is_said_in_chinese(sentence: str) -> None:
    said = blocked_reason_in("zh-CN", sentence)

    assert said != sentence
    assert _CHINESE_CHARACTER.search(said)


@pytest.mark.parametrize("sentence", _NOTIFIED_SENTENCES)
def test_an_english_notice_keeps_the_sentence_the_task_row_holds(sentence: str) -> None:
    assert blocked_reason_in("en", sentence) == sentence


@pytest.mark.parametrize("reason", ["Need the staging API key", "需要你确认发布时间", ""])
def test_a_reason_the_agent_or_the_user_wrote_is_left_as_written(reason: str) -> None:
    assert blocked_reason_in("zh-CN", reason) == reason


def test_a_chinese_notice_of_a_blocked_task_names_the_reason_in_chinese() -> None:
    notice = _format_notification("blocked", "整理文件", APPROVAL_NEEDED_BLOCK_REASON, "zh-CN")

    assert notice == '⚠️ 后台任务已阻塞："整理文件"\n有操作需要审批，但任务在无人值守时运行。请先在安全策略中允许该操作，再继续。'


def test_an_english_notice_of_a_blocked_task_is_the_sentence_as_before() -> None:
    notice = _format_notification("blocked", "tidy files", APPROVAL_NEEDED_BLOCK_REASON, "en")

    assert notice == f'⚠️ Background task blocked: "tidy files"\n{APPROVAL_NEEDED_BLOCK_REASON}'
