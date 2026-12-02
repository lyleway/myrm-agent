"""Live E2E: the background task a Realtime or Gemini Live session dispatches is told to the chat in the language of the app.

Both realtime voice modes POST ``run_background_task`` to ``/voice/realtime-tool-exec``. That request carries no session
language, so the backend records the language the user chose for the app on the task, and the chat notice of the task follows it:
a user of a Chinese app is not answered in English.

Real: the backend process and its database, the saved ``personalSettings.locale``, the route, the kanban dispatcher and worker
and the model of ``.env.test``. The provider's own WebRTC or WebSocket leg is not part of it: the frontends reach the backend
through this route the way this test does.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_realtime_background_locale_live_e2e.py
"""

from __future__ import annotations

import json

import pytest
from cdp_chat.support import fetch_config_value, put_config_value

from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json
from tests.support.e2e_runtime_guard import e2e_lease_heartbeat_loop
from tests.support.voice_handoff_live import json_object, wait_for_the_notice, wait_for_the_worker_to_stop
from tests.support.voice_live_chat import create_agent_chat, prepare_voice_backend

_APP_LOCALE = "zh-CN"


@pytest.fixture(autouse=True)
def _seal_live_http_bootstrap(_chrome_e2e_item_runtime: object | None) -> None:
    """No page is ever opened (the test speaks HTTP only), so the bootstrap phase has nothing left to wait for."""
    _ = _chrome_e2e_item_runtime
    try:
        from e2e_session_runtime.lifecycle import complete_bootstrap_phase

        complete_bootstrap_phase(phase_label="live_http_no_browser")
    except ImportError:
        pass


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_background_task_of_a_realtime_session_is_told_in_the_language_of_the_app() -> None:
    api = get_e2e_api_url()
    prepare_voice_backend(api)
    put_config_value(
        "personalSettings", {**fetch_config_value("personalSettings", api_url=api), "locale": _APP_LOCALE}, api_url=api
    )
    agent_id, chat_id = create_agent_chat(
        api, "You are terse. Answer every request with the single word ok and use no tools.", name="Realtime locale"
    )

    with e2e_lease_heartbeat_loop():
        dispatched = json_object(
            http_json(
                "POST",
                f"{api}/api/v1/voice/realtime-tool-exec",
                {
                    "tool_name": "run_background_task",
                    "arguments": {"task": "Reply with the single word ok."},
                    "agent_id": agent_id,
                    "chat_id": chat_id,
                },
            )
        )
        assert dispatched.get("error") is None, f"the route refused the task: {dispatched}"
        accepted = json.loads(str(dispatched["result"]))
        assert accepted.get("accepted") is True, f"the task was not accepted: {dispatched}"
        task_id = str(accepted["work_id"])

        created = json_object(http_json("GET", f"{api}/api/v1/kanban/tasks/{task_id}"))
        assert json_object(created.get("metadata")).get("locale") == _APP_LOCALE, f"the task lost the app language: {created}"

        ended = wait_for_the_worker_to_stop(api, task_id)
        notice = wait_for_the_notice(api, chat_id, task_id, str(ended.get("status")))

    assert notice is not None, f"the chat was not told how the task ended: {ended}"
    content = str(notice.get("content"))
    assert "后台任务" in content, f"the notice is not in the language of the app: {notice}"
    assert "Background task" not in content, f"the notice is in English: {notice}"
