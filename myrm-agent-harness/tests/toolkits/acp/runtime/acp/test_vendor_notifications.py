"""A notification of an agent's own protocol is no failure of the turn; one the client cannot handle still is.

Qwen sends ``qwen/notify/session/goal-changed`` and ``qwen/notify/session/last-user-prompt`` every turn. The ACP SDK has
no route for them and logs the "method not found" it answers a notification with as an ERROR with a stack trace, which
buries the failures that need a person. These tests send both kinds from the scripted agent over the real SDK and read
what the host's log shows.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.toolkits.acp.runtime.acp._fakes import make_pool, run_turn

_SDK_FAILURE = "Unhandled error while handling notification"
_IGNORED = "acp_vendor_notification_ignored"


async def _turn_that_sends(workspace: Path, method: str, params: dict[str, object]) -> str:
    pool = make_pool()
    try:
        text, _ = await run_turn(
            pool, [], workspace=workspace, prompt=f"/notify {json.dumps({'method': method, 'params': params})}"
        )
    finally:
        await pool.close_all()
    return text


async def _seen(
    caplog: pytest.LogCaptureFixture, wanted: Callable[[logging.LogRecord], bool]
) -> list[logging.LogRecord]:
    """The records that satisfy ``wanted``, waiting for the SDK's task to log them: a notification is handled apart."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10
    while not (found := [record for record in caplog.records if wanted(record)]) and loop.time() < deadline:
        await asyncio.sleep(0.05)
    return found


async def test_a_vendor_notification_with_no_route_is_not_logged_as_an_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    method = "qwen/notify/session/goal-changed"
    with caplog.at_level(logging.DEBUG):
        # The pool closes the agent at once; the debug line is how the test knows the SDK has handled the notification.
        reply = await _turn_that_sends(tmp_path, method, {"goal": "ship it"})
        ignored = await _seen(caplog, lambda record: _IGNORED in record.getMessage())

    assert reply.startswith(f"[notify] {method}")
    assert [record.getMessage() for record in ignored] == [f"{_IGNORED} method={method}"]
    assert not [
        record for record in caplog.records if record.levelno >= logging.ERROR and _SDK_FAILURE in str(record.msg)
    ]


async def test_a_notification_the_client_cannot_handle_is_still_logged_as_an_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        reply = await _turn_that_sends(tmp_path, "session/update", {"nonsense": 1})
        failures = await _seen(caplog, lambda record: _SDK_FAILURE in str(record.msg))

    assert reply.startswith("[notify] session/update")
    assert [(record.levelno, record.getMessage()) for record in failures] == [
        (logging.ERROR, f"{_SDK_FAILURE} method=session/update")
    ]
    assert not [record for record in caplog.records if _IGNORED in record.getMessage()]
