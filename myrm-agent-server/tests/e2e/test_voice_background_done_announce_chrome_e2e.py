"""Chrome E2E for #3 VoiceBackgroundCompletionDuplexAnnounce.

Covers the real WebUI announcement path: a completed voice background task
reaches the browser over the real SSE notification stream, and the frontend
`useGlobalEvents` handler dispatches the `voice-bg-done` CustomEvent that
`VoiceSessionButton` consumes to announce completion over TTS.

Flow (no mocks on the delivery path):
  1. Open the WebUI home route so the global SSE listener is mounted.
  2. Seed a completed voice background task via the local-only fixture
     endpoint (`POST /background-tasks/test/seed-voice-done`), which builds a
     voice Kanban task and publishes BACKGROUND_TASK_DONE through the real
     Kanban event publisher.
  3. The running WebuiVoiceWorkNotifier appends the result message to the
     chat and broadcasts SYSTEM_NOTIFICATION (kind=voice_background_task_done)
     over SSE. `useGlobalEvents` dispatches `voice-bg-done` on window — the
     exact signal `VoiceSessionButton` listens for.

Shared-E2E Chrome runs many tabs, so SSE leadership may be held by another
tab (the page then consumes events via BroadcastChannel forwarding, which is
the real follower path). To make the stream observable deterministically from
this page, an invisible same-origin iframe opens its own EventSource and
forwards each real SSE frame through BroadcastChannel — mirroring exactly how
a leader tab broadcasts to followers. If this page itself wins leadership,
its own EventSource handles the events directly; both cases dispatch
`voice-bg-done` exactly once.

Also asserts the completion message lands in the chat timeline so the
ChatWindow refresh path is covered end to end.

Each outcome is announced with its own headline and toasted at its own level: a
task that finished is a success, one that waits for the user's allowance a warning.
What is spoken is the headline alone, so the blocked one carries a hint that the task
waits for the user, and the reason it waits for is left to the chat.

The `blocked_then_completed` variant seeds a task that stopped for an approval,
was allowed and went on: the page hears both outcomes in that order and the chat
shows one notice per outcome, so the user who was told to allow the command is
also told that the task finished.
"""

from __future__ import annotations

import json
import time

import pytest

from tests.support.chrome_mcp_e2e import (
    dismiss_blocking_modals,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    navigate_mcp_page,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_voice_announce import (
    CHAT_MESSAGE_VISIBLE_JS_TEMPLATE,
    PAGE_DIAGNOSTIC_JS,
    PIN_API_BASE_JS_TEMPLATE,
    SSE_BRIDGE_INSTALL_JS_TEMPLATE,
    SYSTEM_NOTIFICATION_LISTENER_JS,
    TOAST_RECORDER_JS,
    TOASTS_SHOWN_JS_TEMPLATE,
    VOICE_BG_DONE_LISTENER_JS,
    VOICE_BG_DONE_PROBE_JS_TEMPLATE,
    poll_until_ready,
)

_COMPLETED_HEADLINE = "Background task completed"
_BLOCKED_HEADLINE = "Background task blocked"
_COMPLETED_NOTICE = "E2E voice background task result"
# What the blocked notice shows: its headline and the reason it was blocked for.
_BLOCKED_NOTICE = (_BLOCKED_HEADLINE, "allow it in the security policy")
# What the page speaks after the blocked headline, which is all of the notice it speaks.
_BLOCKED_SPOKEN_HINT = "needs your attention"
# The level a headline's toast is styled by: a finished task is a success, one waiting for the user's say a warning.
_TOAST_LEVELS = {_COMPLETED_HEADLINE: "success", _BLOCKED_HEADLINE: "warning"}


@pytest.mark.parametrize("blocked_first", [False, True], ids=["completed", "blocked_then_completed"])
@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.timeout(480)
def test_voice_background_done_dispatches_announce_event(blocked_first: bool) -> None:
    api_base = get_e2e_api_url()
    ui_url = get_e2e_ui_url()

    prepare_e2e_ui_session(api_base)
    warm_ui_route("/")

    # Warm-shell claim may land on a stale tab whose E2E bridge never attaches
    # (settings skeleton + fallback bridge). Retry the open so the orchestrator
    # claims a healthy shell instead of failing the whole test.
    last_open_error: BaseException | None = None
    for attempt in range(1, 4):
        try:
            with open_mcp_page(f"{ui_url}/", timeout_ms=120_000) as (client, page):
                dismiss_blocking_modals(client, page)
                diag = client.evaluate(page, PAGE_DIAGNOSTIC_JS, timeout_sec=10.0)
                assert isinstance(diag, dict), diag
                if diag.get("hasChatBridge") is not True:
                    raise RuntimeError(f"warm shell lacks chat bridge: {diag}")
                print(
                    f"[voice-bg-e2e] attempt={attempt} api_base={api_base} "
                    f"href={diag.get('href')} leader={diag.get('leader')} "
                    f"sse_resources={diag.get('sseResources')}",
                    flush=True,
                )

                # Arm listeners first so no event is missed.
                armed = client.evaluate(page, VOICE_BG_DONE_LISTENER_JS, timeout_sec=10.0)
                assert armed.get("armed") is True, armed
                sys_armed = client.evaluate(page, SYSTEM_NOTIFICATION_LISTENER_JS, timeout_sec=10.0)
                assert sys_armed.get("armed") is True, sys_armed
                toast_armed = client.evaluate(page, TOAST_RECORDER_JS, timeout_sec=10.0)
                assert toast_armed.get("armed") is True, toast_armed

                # Warm-shell reuse may leave a SHPOIB private apiBase on this page while
                # this SHARED test targets the shared backend. Pin the page bindings so
                # any SSE the page opens (own leader connection or retry) targets the
                # same backend the seed endpoint uses.
                pinned = client.evaluate(
                    page,
                    PIN_API_BASE_JS_TEMPLATE.replace("{api_base}", api_base),
                    timeout_sec=10.0,
                )
                assert isinstance(pinned, dict) and str(pinned.get("apiBase") or "").rstrip("/") == api_base.rstrip("/"), pinned

                # Install the SSE bridge so real stream frames reach this page through
                # BroadcastChannel regardless of which tab owns SSE leadership.
                bridge_install = client.evaluate(
                    page,
                    SSE_BRIDGE_INSTALL_JS_TEMPLATE.replace("{sse_url}", f"{api_base}/api/v1/notifications/stream"),
                    timeout_sec=10.0,
                )
                assert bridge_install.get("installed") is True, bridge_install

                # Wait until the stream is observable (bridge open AND has received at
                # least one real SSE frame, own EventSource, or forwarded notifications).
                stream_deadline = time.monotonic() + 30.0
                ready = False
                while time.monotonic() < stream_deadline:
                    diag = client.evaluate(page, PAGE_DIAGNOSTIC_JS, timeout_sec=10.0)
                    if isinstance(diag, dict):
                        bridge_frames = diag.get("bridgeFrames") or []
                        if (
                            (diag.get("bridgeOpen") is True and len(bridge_frames) > 0)
                            or diag.get("sseResources")
                            or diag.get("sysNotifications")
                        ):
                            ready = True
                            break
                    time.sleep(1.0)
                print(
                    f"[voice-bg-e2e] stream_ready={ready} "
                    f"bridge_open={diag.get('bridgeOpen') if isinstance(diag, dict) else None} "
                    f"sse_resources={diag.get('sseResources') if isinstance(diag, dict) else []}",
                    flush=True,
                )
                # Let the SSE connection reconcile before seeding.
                time.sleep(1.0)

                seed = http_json(
                    "POST",
                    f"{api_base}/api/v1/background-tasks/test/seed-voice-done" + ("?blocked_first=true" if blocked_first else ""),
                )
                assert isinstance(seed, dict)
                chat_id = str(seed.get("chat_id") or "")
                assert chat_id.startswith("e2evoice")
                task_id = str(seed.get("task_id") or "")
                assert task_id.startswith("voice-e2e")

                # A task that goes on is announced once per outcome, in the order it went through them.
                headlines = [_BLOCKED_HEADLINE, _COMPLETED_HEADLINE] if blocked_first else [_COMPLETED_HEADLINE]
                probe_js = VOICE_BG_DONE_PROBE_JS_TEMPLATE.replace("{chat_id}", chat_id).replace(
                    "{expected}", json.dumps(headlines)
                )
                last = poll_until_ready(client, page, probe_js, timeout_sec=90.0)
                if last.get("ready") is not True:
                    diag = client.evaluate(page, PAGE_DIAGNOSTIC_JS, timeout_sec=10.0)
                    print(f"[voice-bg-e2e] FAILED diag={diag}", flush=True)
                assert last.get("ready") is True, last
                events = last.get("events")
                assert isinstance(events, list), last
                titles = [str(event.get("title") or "") for event in events if isinstance(event, dict)]
                assert all(any(headline in title for headline in headlines) for title in titles), titles
                first_heard = [next(i for i, title in enumerate(titles) if headline in title) for headline in headlines]
                assert first_heard == sorted(first_heard), titles
                # Only the blocked outcome says the task waits for the user; the reason itself is not spoken.
                assert [_BLOCKED_SPOKEN_HINT in title for title in titles] == [_BLOCKED_HEADLINE in title for title in titles], (
                    titles
                )
                assert not any("allow it in the security policy" in title for title in titles), titles

                # Each outcome is toasted at its own level: a task that waits for the user's allowance is not a success.
                toasts_js = TOASTS_SHOWN_JS_TEMPLATE.replace("{expected}", json.dumps([[h, _TOAST_LEVELS[h]] for h in headlines]))
                toasts = poll_until_ready(client, page, toasts_js, timeout_sec=30.0)
                assert toasts.get("ready") is True, toasts

                # Navigate to the seeded chat; ChatWindow must show the completion line
                # that WebuiVoiceWorkNotifier appended.
                navigate_mcp_page(
                    client,
                    page,
                    f"{ui_url}/{chat_id}",
                    timeout_ms=60_000,
                )
                shown = [*_BLOCKED_NOTICE, _COMPLETED_NOTICE] if blocked_first else [_COMPLETED_NOTICE]
                message_ready = wait_for_state(
                    client,
                    page,
                    CHAT_MESSAGE_VISIBLE_JS_TEMPLATE.replace("{needles}", json.dumps(shown)),
                    timeout_sec=60.0,
                )
                assert message_ready.get("ready") is True, message_ready
            break
        except (RuntimeError, TimeoutError, AssertionError) as exc:
            last_open_error = exc
            print(
                f"[voice-bg-e2e] attempt={attempt} failed: {type(exc).__name__}: {str(exc)[:220]}",
                flush=True,
            )
            time.sleep(3.0)
    else:
        raise RuntimeError(f"all warm-shell open attempts failed: {last_open_error}")
