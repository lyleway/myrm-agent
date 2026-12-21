"""Chrome E2E: changing the admin password cuts what a signed-in browser holds open, and the admin password has one failure budget.

Real business flows on a private backend, no mock. A browser that signed in with a login link holds the session the revocation
retires; the admin changes the password from another client or types in Settings > System. What the backend did is read from
the browser's own side (how its connections ended, the status of its requests) and through the product's own APIs
(`tests/support/revocation_browser.py` and `tests/support/revocation_turn.py` have the steps).

Connections (the password is required, the browser signed in with a login link)::

    the browser holds the workspace event stream and a terminal WebSocket open with its session, through the UI server's
    forwarding hop, and a request of the machine itself holds another event stream
    another client changes the admin password
    -> the browser's stream ends cleanly (200, no transport error) within seconds, long before the hop's own 30 s cut of an
       idle stream; its terminal socket closes with 4401 and a clean close; the machine's own stream is still open
    -> the shell itself goes on: the admin's next session still lists it, not exited

Turn (the same, with a real model)::

    the browser asks the model for a long answer and reads its first words
    another client changes the admin password
    -> the browser's stream of the turn ends before the answer is complete
    -> the turn carries on and finishes: the whole answer, its closing line included, is stored in the chat as complete

Failure budget (an admin exists)::

    wrong current passwords are typed in Settings > System until the backend refuses with 429
    -> five are answered 400 and the sixth 429, and Settings shows the backend's reason
    -> a login from the same page is refused too, and the API says how long to wait: one budget serves both forms
    -> the right current password is refused as well while it lasts, and the password is the old one when it ends

A local WebUI trusts loopback browsers, so only a request that carries a session on a host that requires the password can be
revoked: the revocation tests switch "Require password" on first and end with it off, on the password the next run starts from.

Formal runs, one test per run::

    ./myrm-dev test --detach -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_credential_revocation_chrome_e2e.py::<test name>
"""

from __future__ import annotations

import time
import uuid

import httpx
import pytest

from tests.support.chrome_mcp_e2e import (
    dismiss_blocking_modals,
    get_e2e_api_url,
    guarded_httpx_request,
    navigate_mcp_page,
    open_settings_subroute,
)
from tests.support.e2e_provider_seed import build_e2e_model_selection, seed_live_e2e_providers
from tests.support.e2e_runtime_guard import heartbeat_once
from tests.support.revocation_browser import (
    SOCKET_CLOSED,
    SOCKET_OPEN,
    STREAM_ENDED,
    STREAM_FAILED,
    end_terminal,
    read_probe,
    request_json_from_page,
    restore_admin_account,
    start_stream_probe,
    start_terminal_probe,
    wait_for_probe,
)
from tests.support.revocation_turn import stored_answer, stream_turn, wait_until_turn_has_ended
from tests.support.webui_link_browser import (
    NEW_PASSWORD,
    PASSWORD,
    USERNAME,
    auth_call,
    change_password_in_settings,
    exchange_status,
    issue_token,
    page_origin,
    sign_in_as_admin,
    wait_for_app,
    wait_for_text,
    warm_routes,
)

_SESSION_STREAM = "sessionStreamProbe"
_MACHINE_STREAM = "machineStreamProbe"
_TERMINAL = "terminalProbe"
# What a revoked connection is told: the WebSocket close code the server picks for "credential revoked".
_REVOKED_CLOSE_CODE = 4401
# The UI server's forwarding hop cuts a stream that stays silent at 30 s; one that ends well before that was ended by the backend.
_BACKEND_ENDS_STREAM_WITHIN_MS = 20_000
_CONNECTION_WAIT_SEC = 10.0
_OBSERVATION_SEC = 3.0

_WRONG_PASSWORD = "Wr0ng!Pass-9"
_BUDGET_WINDOW_SEC = 60.0

_SENTINEL = "REVOKE-TURN-DONE-4411"
_TURN_PROMPT = (
    "Do not use any tools. Write the whole numbers from 1 to 300, one per line, each followed by a dash and the name of a "
    f"different fruit. After the last line write {_SENTINEL} on a line of its own and nothing after it."
)
_TURN_STREAM_ENDS_WITHIN_SEC = 15.0


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_a_password_change_ends_the_stream_and_the_terminal_a_signed_in_browser_holds() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    warm_routes(api_url, "/settings", "/auth/login", "/")

    password = PASSWORD
    terminal_id = ""
    with httpx.Client() as admin:
        try:
            sign_in_as_admin(admin, api_url)
            auth_call(admin, api_url, "PUT", "protection", require_password=True)
            link_token = issue_token(admin, api_url)

            with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
                dismiss_blocking_modals(browser, page)
                origin = page_origin(browser, page)
                assert exchange_status(browser, page, origin, link_token) == 200, "the login link was refused"
                wait_for_app(browser, page)

                # A document that is not the app: only the connections it opens itself can react to the revocation, and
                # they reach the backend the way a user's browser does, through the UI server's forwarding hop.
                navigate_mcp_page(browser, page, f"{origin}/api/v1/health")
                status, opened = request_json_from_page(browser, page, "POST", "/api/v1/terminal/sessions", {})
                assert status == 201 and isinstance(opened, dict), f"the terminal was not opened: {status} {opened}"
                terminal_id = str(opened["id"])
                start_terminal_probe(browser, page, _TERMINAL, terminal_id)
                start_stream_probe(browser, page, _SESSION_STREAM, with_session=True)
                start_stream_probe(browser, page, _MACHINE_STREAM, with_session=False)
                wait_for_probe(
                    browser,
                    page,
                    _TERMINAL,
                    lambda probe: probe["status"] == SOCKET_OPEN,
                    timeout_sec=15.0,
                    what="the terminal socket opening",
                )
                time.sleep(_OBSERVATION_SEC)
                for name in (_SESSION_STREAM, _MACHINE_STREAM):
                    held = read_probe(browser, page, name)
                    assert held["status"] in ("pending", "open") and held["httpStatus"] in (None, 200), f"{name}: {held}"
                assert read_probe(browser, page, _TERMINAL)["status"] == SOCKET_OPEN

                # Set before the call, so the cleanup also covers a change whose answer never reached the test.
                password = NEW_PASSWORD
                auth_call(admin, api_url, "POST", "change-password", current_password=PASSWORD, new_password=NEW_PASSWORD)

                closed = wait_for_probe(
                    browser,
                    page,
                    _TERMINAL,
                    lambda probe: probe["status"] == SOCKET_CLOSED,
                    timeout_sec=_CONNECTION_WAIT_SEC,
                    what="the terminal socket closing",
                )
                assert closed["closeCode"] == _REVOKED_CLOSE_CODE and closed["wasClean"] is True, f"the terminal socket: {closed}"
                ended = wait_for_probe(
                    browser,
                    page,
                    _SESSION_STREAM,
                    lambda probe: probe["status"] in (STREAM_ENDED, STREAM_FAILED),
                    timeout_sec=_CONNECTION_WAIT_SEC,
                    what="the event stream ending",
                )
                assert ended["status"] == STREAM_ENDED, f"the session's stream did not end cleanly: {ended}"
                assert ended["httpStatus"] == 200 and "text/event-stream" in str(ended["contentType"]), ended
                elapsed_ms = ended["elapsedMs"]
                assert isinstance(elapsed_ms, int) and elapsed_ms < _BACKEND_ENDS_STREAM_WITHIN_MS, (
                    f"the stream ended after {elapsed_ms} ms: the forwarding hop's own cut of a silent stream, not the backend: {ended}"
                )

                # What the password change is not about: a request of the machine itself carries no session.
                time.sleep(_OBSERVATION_SEC)
                machine = read_probe(browser, page, _MACHINE_STREAM)
                assert machine["status"] in ("pending", "open"), f"the machine's own stream was cut: {machine}"

                # Cutting the socket is not ending the shell: the admin's next session still has it, running.
                auth_call(admin, api_url, "POST", "login", username=USERNAME, password=NEW_PASSWORD)
                listed = guarded_httpx_request(admin, "GET", f"{api_url}/api/v1/terminal/sessions", timeout=30.0)
                assert listed.status_code == 200, listed.text
                shells = [shell for shell in listed.json() if shell["id"] == terminal_id]
                assert shells and shells[0]["exit_code"] is None, f"the terminal did not survive its socket: {shells}"
                print(f"REVOCATION_CONNECTIONS: terminal={closed} stream={ended} machine={machine}", flush=True)
        finally:
            if terminal_id:
                end_terminal(admin, api_url, password, terminal_id)
            restore_admin_account(admin, api_url, password)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.timeout(600)
def test_wrong_current_passwords_typed_in_settings_lock_the_login_form_too() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    warm_routes(api_url, "/settings", "/auth/login", "/")

    with httpx.Client() as admin:
        sign_in_as_admin(admin, api_url)

        with open_settings_subroute("/settings/system", timeout_ms=120_000) as (browser, page):
            dismiss_blocking_modals(browser, page)

            answers: list[int] = []
            while 429 not in answers and len(answers) < 8:
                answers.append(change_password_in_settings(browser, page, _WRONG_PASSWORD, NEW_PASSWORD))
            assert answers == [400] * 5 + [429], f"the change-password form answered {answers}"
            wait_for_text(browser, page, "Too many failed attempts")

            login = {"username": USERNAME, "password": PASSWORD}
            status, _ = request_json_from_page(browser, page, "POST", "/webui/auth/login", login)
            assert status == 429, f"the login form was not refused while the password form is locked: {status}"

            # The API says how long to wait. The app page cannot read that header: its runtime binding sends calls to the
            # backend from another origin, and the browser shows such a response's safelisted headers only.
            refused = guarded_httpx_request(admin, "POST", f"{api_url}/webui/auth/login", json=login, timeout=30.0)
            retry_after = refused.headers.get("retry-after", "")
            assert refused.status_code == 429, f"the login API was not refused: {refused.status_code}"
            assert retry_after.isdigit() and 1 <= int(retry_after) <= _BUDGET_WINDOW_SEC, f"Retry-After: {retry_after!r}"

            # Locked is locked: the right current password is refused too, and so it changed nothing.
            assert change_password_in_settings(browser, page, PASSWORD, NEW_PASSWORD) == 429

            started = time.monotonic()
            while True:
                heartbeat_once()
                status, _ = request_json_from_page(browser, page, "POST", "/webui/auth/login", login)
                if status == 200:
                    break
                assert status == 429, f"the login answered {status} while the lock was running out"
                assert time.monotonic() - started < _BUDGET_WINDOW_SEC + 30.0, "the lock outlasted its window"
                time.sleep(5.0)
            print(
                f"REVOCATION_BUDGET: form_answers={answers} retry_after_s={retry_after} "
                f"lock_lasted_s={time.monotonic() - started:.0f} login_after_lock={status}",
                flush=True,
            )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.timeout(600)
def test_a_password_change_cuts_the_stream_of_a_turn_and_the_turn_still_finishes() -> None:
    api_url = get_e2e_api_url().rstrip("/")
    seed_live_e2e_providers(api_url)
    request: dict[str, object] = {
        "messageId": f"revoke-msg-{uuid.uuid4().hex[:12]}",
        "chatId": f"revoke-{uuid.uuid4().hex[:10]}",
        "query": _TURN_PROMPT,
        "modelSelection": build_e2e_model_selection(use_lite=True),
        "actionMode": "agent",
        "memoryRequireConfirmation": False,
        "enableMemoryAutoExtraction": False,
    }
    chat_id = str(request["chatId"])

    password = PASSWORD

    def change_password() -> None:
        nonlocal password
        # Set before the call, so the cleanup also covers a change whose answer never reached the test.
        password = NEW_PASSWORD
        auth_call(admin, api_url, "POST", "change-password", current_password=PASSWORD, new_password=NEW_PASSWORD)

    with httpx.Client() as admin, httpx.Client() as browser:
        try:
            sign_in_as_admin(admin, api_url)
            auth_call(admin, api_url, "PUT", "protection", require_password=True)
            auth_call(browser, api_url, "POST", "login", username=USERNAME, password=PASSWORD)
            created = browser.post(f"{api_url}/api/v1/chats/", json={"chat_id": chat_id}, timeout=30.0)
            assert created.status_code == 200, created.text

            streamed = stream_turn(browser, api_url, request, change_password)

            timeline = (
                f"first words at {streamed.first_words_at}s, the change took {streamed.action_took:.2f}s, "
                f"last words at {streamed.last_words_at}s, stream ended at {streamed.ended_at:.2f}s ({streamed.ended_by}), "
                f"{len(streamed.text)} chars read"
            )
            assert not streamed.errors, f"the turn failed before the password changed: {streamed.errors}"
            assert streamed.first_words_at is not None, "no answer words arrived, so there was no turn to cut"
            assert _SENTINEL not in streamed.text, f"the stream was not cut, it carried the whole answer: {timeline}"
            outlived = streamed.ended_at - streamed.first_words_at - streamed.action_took
            assert outlived < _TURN_STREAM_ENDS_WITHIN_SEC, (
                f"the stream outlived the password change by {outlived:.1f}s: {timeline}"
            )

            seen_running = wait_until_turn_has_ended(admin, api_url, chat_id)
            status, answer = stored_answer(admin, api_url, chat_id)
            print(
                f"REVOCATION_TURN: {timeline}; running_after_cut={seen_running} stored_status={status} stored_chars={len(answer)}",
                flush=True,
            )
            assert status == "complete", f"the turn was stored as {status!r}, not as a finished turn"
            assert _SENTINEL in answer, f"the stored answer stops short of its closing line: ...{answer[-200:]!r}"
            assert len(answer) > len(streamed.text), "the turn stored no more than the browser had already read"
        finally:
            restore_admin_account(admin, api_url, password)
