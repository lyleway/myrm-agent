"""Chrome LIVE E2E: the Stop button of a chat page that sent the turn itself, pressed while the model writes its answer.

Real business flow, no mocks and no API shortcut for the chat turn; the model is the one ``.env.test`` names:

    user types a request that makes the model write a long answer and presses send -> the page offers Stop
    -> the user presses it -> the server's run ends, the page stops streaming and the stored turn says it was stopped
    -> the answer reads as stopped and nothing in it moves any more
    -> the user reloads the chat and the reply carries the notice that its generation was stopped.

The page is read the way ``test_stop_settles_run_chrome_e2e.py`` does (the run in flight moves, the stopped run is marked cancelled
and at rest, the page does not attach to it again) and every claim that fails is reported together. Stop pressed while the model reasons is the case of
``test_stop_while_reasoning_chrome_e2e.py``: a real model decides by itself whether it reasons, that case needs it to.

The page holds the request stream it opened itself (the controller ``sendMessage`` sets), the path every user takes. A page that
attached to a run the server started is the case of ``test_approval_timer_resume_chrome_e2e.py``.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_chat_stop_button_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tests.support.chrome_approval_turn import STOP_LIST_ANSWER, run_one_turn
from tests.support.chrome_chat_page_observe import (
    backend_cancel_lines,
    last_completion_status,
    reload_the_chat,
    stored_assistant_turns,
    stored_reply_is_final,
    turn_state,
    wait_until_not_streaming,
    wait_until_the_turn_ends,
)
from tests.support.chrome_chat_page_stop import attach_origins, finished_fetches, press_stop
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, wait_for_state
from tests.support.chrome_run_settle import in_flight_motion_claims, read_stopped_run, reattach_claims, stopped_run_claims
from tests.support.chrome_skill_hooks_composer import describe_page
from tests.support.chrome_skill_hooks_live_e2e import SkillChat
from tests.support.e2e_runtime_guard import E2EResourceLedger

# A turn stopped before the model wrote anything stores no assistant turn (the session is committed with the first output);
# the Stop lands once a few bullets of the answer are on screen.
_BULLETS_BEFORE_STOP = 5
_MOTION_SECONDS = 60.0

_LOCALES_DIR = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "locales"
_LOCALES = ("en", "zh")
_NOTICE_ON_PAGE_TIMEOUT_SEC = 60.0


def _stopped_notice_on_page_js() -> str:
    """Ready once the notice under a stopped reply (``chat.message.cancelled``, in any shipped locale) is on the page once."""
    notices = [
        json.loads((_LOCALES_DIR / f"{locale}.json").read_text(encoding="utf-8"))["chat"]["message"]["cancelled"]
        for locale in _LOCALES
    ]
    return f"""(() => {{
  const text = document.body?.innerText ?? '';
  const shown = {json.dumps(notices, ensure_ascii=False)}.map((notice) => text.split(notice).length - 1).reduce((a, b) => a + b, 0);
  return {{ ready: shown === 1, shown }};
}})()"""


def _trace(stage: str, detail: object) -> None:
    print(f"E2E_CHAT_STOP_{stage}: {detail}", flush=True)


def _wait_for_a_stored_assistant_turn(probe: SkillChat, *, timeout_sec: float = 30.0) -> None:
    """The turn is stored after the server reports no run any more; a missing row after the wait is the finding."""
    deadline = time.monotonic() + timeout_sec
    while not stored_assistant_turns(probe):
        assert time.monotonic() < deadline, (
            f"no assistant turn stored {timeout_sec:.0f}s after the run ended; backend cancel lines: {backend_cancel_lines(probe)!r}"
        )
        time.sleep(1.0)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_stop_pressed_on_a_turn_the_page_sent_ends_that_turn(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    def stop_the_turn_the_page_sent(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        turn_when_sent = turn_state(probe)
        claims = in_flight_motion_claims(client, page, "P1", timeout_sec=_MOTION_SECONDS)
        try:
            page_reaction = press_stop(client, page, min_bullets=_BULLETS_BEFORE_STOP, require_controller=False)
        except AssertionError as error:
            raise AssertionError(
                f"{error}; server turn when the message was stored: {turn_when_sent}; server turn now: "
                f"{turn_state(probe)}; stored turns: {stored_assistant_turns(probe)}; {describe_page(client, page)}; "
                f"page requests that ended: {finished_fetches(client, page)}"
            ) from error
        pressed_at = time.monotonic()
        wait_until_not_streaming(client, page)
        stopped = read_stopped_run(client, page, pressed_at=pressed_at)
        origins = attach_origins(client, page)
        _trace("WRITING", f"{stopped.run}; {stopped.summary}; attach requests started from: {origins}")
        claims.extend(stopped_run_claims(stopped))
        claims.extend(reattach_claims(origins))
        wait_until_the_turn_ends(probe)
        _wait_for_a_stored_assistant_turn(probe)
        outcome = (
            f"server turn when the message was stored: {turn_when_sent}; stored turns: {stored_assistant_turns(probe)}; "
            f"the page's reaction to Stop: {page_reaction}; backend cancel lines: {backend_cancel_lines(probe)!r}"
        )
        assert not stored_reply_is_final(probe), f"the run finished its whole answer although Stop was pressed; {outcome}"
        assert last_completion_status(probe) == "cancelled", f"the stored turn is not marked stopped; {outcome}"

        reload_the_chat(client, page, chat_url)
        try:
            wait_for_state(client, page, _stopped_notice_on_page_js(), timeout_sec=_NOTICE_ON_PAGE_TIMEOUT_SEC)
        except AssertionError as error:
            raise AssertionError(
                f"the reloaded chat does not show the notice of a stopped reply exactly once: {error}; {describe_page(client, page)}"
            ) from error
        assert not claims, "\n".join(claims)

    run_one_turn(
        tmp_path,
        e2e_resource_ledger,
        "pagestop",
        f"Use no tool. {STOP_LIST_ANSWER}",
        stop_the_turn_the_page_sent,
        asks_approval=False,
    )
