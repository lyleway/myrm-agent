"""Chrome E2E: a compaction the real model needs minutes for outlives the proxy, a reload and a lost connection.

A long chat takes the real model minutes to summarise. The proxy in front of the server may not let one request live that
long (Next's rewrite cuts it off after 30 seconds, an operator's Nginx after 60), and in that time the page may be
reloaded or lose the server. So the server accepts the compaction at once and runs it on its own, and a page only asks for
it by its id: the proxy sees nothing but short requests; a page reloaded while the model is still writing presses compress
again and is handed the run that is going, not a second one; a page that cannot reach the server keeps asking for a
minute, then says the compression failed and gives the compress button back, while the compaction it gave up on still
finishes and is stored, and the page works again once the server answers.
"""

from __future__ import annotations

import time
import uuid

import pytest
from cdp_chat.support import get_e2e_api_url, get_e2e_ui_url

from tests.support.chrome_mcp_e2e import http_json_once, reload_mcp_page, wait_for_state
from tests.support.context_compaction_e2e import (
    LONG_CHAT_ROUNDS,
    PROJECT_CODENAME,
    chat_page,
    create_dormant_chat,
    ensure_locale,
    locale_text,
    open_chat,
    prepare_live_model,
    read_compaction_state,
)
from tests.support.context_compaction_outage import (
    cut_compaction_polls,
    read_cut_polls,
    read_run,
    restore_compaction_polls,
    wait_for_compact_run_id,
    wait_for_run_end,
)
from tests.support.context_compaction_requests import read_compact_requests, record_compact_requests
from tests.support.context_compaction_ui import (
    compressing_js,
    outcome_js,
    panel_ready_js,
    press_compress_js,
    rearm_compress_js,
    tokens_from_shown,
)

# Usage the last reply recorded; the panel offers "compress" from 30 %.
_RECORDED_USAGE_PERCENT = 55.0
# The summary is written by the real model over the whole history; a run was seen to last three minutes, and the server
# itself only ends one after ten.
_COMPACTION_TIMEOUT_SEC = 300.0
_TOKENS_PLACEHOLDER = "{tokens}"
# How long the page may keep failing to reach the server before it stops waiting (COMPACT_POLL_OUTAGE_LIMIT_MS). A page that
# counted failed polls instead would stop within seconds; one that never stopped would wait for its eleven-minute deadline.
_OUTAGE_LIMIT_SEC = 60.0
_GIVE_UP_SLACK_SEC = 40.0
_GIVE_UP_TIMEOUT_SEC = _OUTAGE_LIMIT_SEC + 90.0
# The server's reasons for a compaction that has nothing left to compress.
_NOTHING_REASONS = {"too_few_messages", "no_compactable_messages"}
# How long Next lets one request it rewrites to the backend live (next.config.ts sets no proxyTimeout); a compaction that
# lasts less proves nothing about the proxy.
_NEXT_PROXY_LIMIT_SEC = 30.0
# The request that starts a compaction is answered at once, not when the model is done.
_ACCEPTED_WITHIN_SEC = 5.0


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_compaction_longer_than_the_proxy_limit_is_asked_for_by_its_id_through_the_proxy_with_live_model() -> None:
    """Start a real compaction through the product's own Next proxy and ask for it there: it outlasts a request, not a run."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_live_model(api_url)

    chat_id = f"e2eproxycompact{uuid.uuid4().hex[:8]}"
    create_dormant_chat(api_url, chat_id, context_usage_percent=_RECORDED_USAGE_PERCENT, rounds=LONG_CHAT_ROUNDS)

    # The pages of these tests talk to the private backend itself; a user's browser goes through the proxy that serves the
    # page, which forwards /api/v1 to the backend, and so does this.
    started_at = time.monotonic()
    status, accepted = http_json_once("POST", f"{ui_url}/api/v1/chats/{chat_id}/compact")
    accepted_after = time.monotonic() - started_at
    data = accepted.get("data") if isinstance(accepted, dict) else None
    assert status == 202 and isinstance(data, dict) and isinstance(data.get("run_id"), str), (status, accepted)
    assert accepted_after < _ACCEPTED_WITHIN_SEC, f"the proxy waited {accepted_after:.1f} s for the model before it answered"

    ended = wait_for_run_end(ui_url, chat_id, str(data["run_id"]), timeout_sec=_COMPACTION_TIMEOUT_SEC)
    lasted = time.monotonic() - started_at
    result = ended.get("result")
    assert ended["status"] == "succeeded" and isinstance(result, dict) and result["compacted"] is True, ended
    assert lasted > _NEXT_PROXY_LIMIT_SEC, (
        f"the compaction took {lasted:.1f} s, less than the {_NEXT_PROXY_LIMIT_SEC:.0f} s the proxy allows a request: "
        "this run says nothing about the proxy"
    )
    stored = read_compaction_state(api_url, chat_id)
    saved = stored["tokens_saved"]
    assert stored["summary_persisted"] is True and isinstance(saved, int) and saved == result["tokens_saved"] > 0, (
        stored,
        result,
    )
    assert PROJECT_CODENAME in str(stored["summary"]), f"codename lost from summary: {str(stored['summary'])[:600]}"
    print(
        f"E2E_COMPACT_PROXY chat={chat_id} run={data['run_id']} accepted_after_ms={accepted_after * 1000:.0f} lasted_s={lasted:.1f}"
    )
    print(f"E2E_COMPACT_PROXY run={ended}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_page_reloaded_while_the_model_is_summarising_asks_again_and_joins_the_run_with_live_model() -> None:
    """Press compress, reload the page while the real model writes, press again: the new page reads the run that was going, zh."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_live_model(api_url)

    chat_id = f"e2ereloadcompact{uuid.uuid4().hex[:8]}"
    create_dormant_chat(api_url, chat_id, context_usage_percent=_RECORDED_USAGE_PERCENT, rounds=LONG_CHAT_ROUNDS)
    head, tail = locale_text("zh", "chat", "contextUsage", "strategy", "compressSuccess").split(_TOKENS_PLACEHOLDER)

    with chat_page(ui_url, chat_id) as (client, page, page_url):
        ensure_locale(client, page, "zh", page_url=page_url)
        open_chat(client, page, chat_id, page_url)
        record_compact_requests(client, page)
        wait_for_state(client, page, panel_ready_js("zh"), timeout_sec=90.0, page_url=page_url)
        wait_for_state(client, page, press_compress_js("zh"), timeout_sec=30.0, page_url=page_url)
        # The server accepted the compression and named the run; the page is now waiting on the real model.
        wait_for_state(client, page, compressing_js("zh"), timeout_sec=30.0, page_url=page_url)
        run_id = wait_for_compact_run_id(client, page, page_url)

        # The user reloads: the page that asked is gone, and nothing in the new one knows a compaction is going on.
        reload_mcp_page(client, page, target_url=page_url, timeout_ms=90_000)
        open_chat(client, page, chat_id, page_url)
        record_compact_requests(client, page)
        wait_for_state(client, page, panel_ready_js("zh"), timeout_sec=90.0, page_url=page_url)
        going = read_run(api_url, chat_id, run_id)
        assert going["status"] == "running", f"the compaction ended before the reloaded page could ask for it: {going}"

        wait_for_state(client, page, press_compress_js("zh"), timeout_sec=30.0, page_url=page_url)
        outcome = wait_for_state(
            client, page, outcome_js(head=head, tail=tail), timeout_sec=_COMPACTION_TIMEOUT_SEC, page_url=page_url
        )
        [asked_again] = read_compact_requests(client, page)
        joined_run_id = wait_for_compact_run_id(client, page, page_url)

    ended = read_run(api_url, chat_id, run_id)
    result = ended.get("result")
    assert ended["status"] == "succeeded" and isinstance(result, dict) and result["compacted"] is True, ended
    assert joined_run_id == run_id, f"the reloaded page started its own compaction ({joined_run_id}) instead of joining {run_id}"
    assert (asked_again.status, asked_again.error, asked_again.state) == (202, None, "succeeded"), asked_again
    assert asked_again.result == result, f"the page read another result than the run's: {asked_again.result} vs {result}"
    stored = read_compaction_state(api_url, chat_id)
    saved = stored["tokens_saved"]
    assert stored["summary_persisted"] is True and isinstance(saved, int) and saved == result["tokens_saved"] > 0, (
        stored,
        result,
    )
    assert abs(tokens_from_shown(str(outcome["shown"])) - saved) <= 60, f"panel shows {outcome['shown']!r}, server stored {saved}"
    assert PROJECT_CODENAME in str(stored["summary"]), f"codename lost from summary: {str(stored['summary'])[:600]}"
    print(f"E2E_COMPACT_RELOAD chat={chat_id} run={run_id} joined_after_ms={asked_again.ms} saved={saved}")
    print(f"E2E_COMPACT_RELOAD request={asked_again} run={ended}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_page_cut_off_from_the_server_gives_up_after_a_minute_and_the_compaction_still_finishes_with_live_model() -> None:
    """Press compress, then every poll fails: the page waits a minute, says it failed, and the real model's summary is stored anyway, en."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_live_model(api_url)

    chat_id = f"e2eoutagecompact{uuid.uuid4().hex[:8]}"
    create_dormant_chat(api_url, chat_id, context_usage_percent=_RECORDED_USAGE_PERCENT, rounds=LONG_CHAT_ROUNDS)
    failed = locale_text("en", "chat", "compact", "failed")
    nothing = locale_text("en", "chat", "compact", "skip", "nothing")

    with chat_page(ui_url, chat_id) as (client, page, page_url):
        ensure_locale(client, page, "en", page_url=page_url)
        open_chat(client, page, chat_id, page_url)
        record_compact_requests(client, page)
        wait_for_state(client, page, panel_ready_js("en"), timeout_sec=90.0, page_url=page_url)

        # The compression is accepted, then the page loses the server: every poll after it fails.
        cut_compaction_polls(client, page)
        wait_for_state(client, page, press_compress_js("en"), timeout_sec=30.0, page_url=page_url)
        pressed_at = time.monotonic()
        wait_for_state(client, page, compressing_js("en"), timeout_sec=30.0, page_url=page_url)
        run_id = wait_for_compact_run_id(client, page, page_url)

        wait_for_state(client, page, outcome_js(head=failed, tail=""), timeout_sec=_GIVE_UP_TIMEOUT_SEC, page_url=page_url)
        waited = time.monotonic() - pressed_at
        refused, asked_for = read_cut_polls(client, page)
        # The compress button is back, so the user can press it again.
        wait_for_state(client, page, panel_ready_js("en"), timeout_sec=30.0, page_url=page_url)

        # The compaction the page gave up on went on without it.
        restore_compaction_polls(client, page)
        ended = wait_for_run_end(api_url, chat_id, run_id, timeout_sec=_COMPACTION_TIMEOUT_SEC)
        result = ended.get("result")
        assert ended["status"] == "succeeded" and isinstance(result, dict) and result["compacted"] is True, ended

        # The server answers again: the page works, and the chat it could not wait for has nothing left to compress.
        client.evaluate(page, rearm_compress_js(), timeout_sec=15.0)
        wait_for_state(client, page, press_compress_js("en"), timeout_sec=30.0, page_url=page_url)
        wait_for_state(client, page, outcome_js(head=nothing, tail=""), timeout_sec=90.0, page_url=page_url)
        started, declined = read_compact_requests(client, page)

    assert _OUTAGE_LIMIT_SEC - 2.0 <= waited <= _OUTAGE_LIMIT_SEC + _GIVE_UP_SLACK_SEC, (
        f"the page gave up {waited:.1f} s after the press, not after the {_OUTAGE_LIMIT_SEC:.0f} s of failed polls it allows"
    )
    assert refused >= 20, f"the page asked {refused} times in {asked_for:.1f} s: it gave up on a count, not on the time"
    assert _OUTAGE_LIMIT_SEC - 1.0 <= asked_for <= _OUTAGE_LIMIT_SEC + _GIVE_UP_SLACK_SEC, (
        f"the polls kept failing for {asked_for:.1f} s before the page stopped asking"
    )
    assert (started.status, started.error, started.state) == (202, None, None), (
        f"the page saw an end it could not have: {started}"
    )
    assert (declined.status, declined.error, declined.state, declined.compacted) == (202, None, "succeeded", False), declined
    assert declined.reason in _NOTHING_REASONS, declined
    stored = read_compaction_state(api_url, chat_id)
    saved = stored["tokens_saved"]
    assert stored["summary_persisted"] is True and isinstance(saved, int) and saved == result["tokens_saved"] > 0, (
        stored,
        result,
    )
    assert PROJECT_CODENAME in str(stored["summary"]), f"codename lost from summary: {str(stored['summary'])[:600]}"
    print(
        f"E2E_COMPACT_OUTAGE chat={chat_id} run={run_id} gave_up_after_s={waited:.1f} refused={refused} asked_for_s={asked_for:.1f}"
    )
    print(f"E2E_COMPACT_OUTAGE started={started} declined={declined} run={ended}")
