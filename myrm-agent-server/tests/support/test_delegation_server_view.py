"""Unit tests: what a delegation E2E reads of the backend (the backend answers with scripted rows and a scripted log)."""

from __future__ import annotations

import pytest

from tests.support import delegation_server_view as view


def test_rows_are_what_the_server_lists_and_only_its_objects(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[str] = []

    def fake_http_json(method: str, url: str) -> object:
        requested.append(f"{method} {url}")
        return {"data": [{"status": "running"}, "not a row", {"status": "completed"}]}

    monkeypatch.setattr(view, "http_json", fake_http_json)
    monkeypatch.setattr(view, "get_e2e_api_url", lambda: "http://backend")

    assert view.subagent_rows("chat-1") == [{"status": "running"}, {"status": "completed"}]
    assert requested == ["GET http://backend/api/v1/chats/chat-1/subagents"]


def test_a_reply_that_is_not_a_list_of_rows_fails_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(view, "http_json", lambda method, url: {"data": None})
    monkeypatch.setattr(view, "get_e2e_api_url", lambda: "http://backend")

    with pytest.raises(AssertionError):
        view.subagent_rows("chat-1")


def test_statuses_are_counted_per_status() -> None:
    rows: list[dict[str, object]] = [{"status": "completed"}, {"status": "running"}, {"status": "completed"}, {}]

    assert view.status_counts(rows) == {"completed": 2, "running": 1, "None": 1}


def test_a_workers_reply_is_cut_to_its_start_and_a_missing_one_reads_as_none() -> None:
    long_reply = "It finished. " + "x" * 300
    rows: list[dict[str, object]] = [
        {"status": "completed", "duration_seconds": 12.4, "result": long_reply},
        {"status": "running", "duration_seconds": 3.0},
    ]

    replies = view.worker_replies(rows)

    assert replies[0] == ("completed", 12.4, long_reply[:100])
    assert replies[1] == ("running", 3.0, "None")


def test_the_shell_log_keeps_the_lines_about_shells_and_the_newest_ones_only() -> None:
    log = "\n".join(
        [
            "INFO unrelated line",
            *(f" [LocalExecutor] Creating new Bash session: key-{number}" for number in range(view.SHELL_LOG_LINES + 5)),
            "INFO another unrelated line",
            "WARNING the step was terminated by SIGTERM",
        ]
    )

    lines = view.shell_log_lines(log)

    assert len(lines) == view.SHELL_LOG_LINES
    assert lines[-1] == "WARNING the step was terminated by SIGTERM"
    assert lines[0] == " [LocalExecutor] Creating new Bash session: key-6"
    assert all("unrelated" not in line for line in lines)


def test_the_shell_log_tells_when_the_unit_of_the_shells_was_built_replaced_or_kept() -> None:
    log = "\n".join(
        [
            "WARNING execution_cache_replace scope=c1:default fingerprint_changed",
            "INFO unrelated line",
            "WARNING execution_cache_replace_deferred scope=c1:default reason=config_changed_running_children",
            "WARNING execution_cache_reuse scope=c1:default",
            "WARNING execution_cache_created scope=c1:default",
        ]
    )

    assert view.shell_log_lines(log) == [
        "WARNING execution_cache_replace scope=c1:default fingerprint_changed",
        "WARNING execution_cache_replace_deferred scope=c1:default reason=config_changed_running_children",
        "WARNING execution_cache_reuse scope=c1:default",
        "WARNING execution_cache_created scope=c1:default",
    ]


def test_the_shell_log_reads_the_backend_log_after_the_offset(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, int]] = []

    def fake_backend_log_since(api_url: str, offset: int, *, limit: int) -> str:
        asked.append((api_url, offset))
        return " [LocalExecutor] Granted directories changed, closing Bash session: chat-1#grants:ab12\nINFO other"

    monkeypatch.setattr(view, "backend_log_since", fake_backend_log_since)
    monkeypatch.setattr(view, "get_e2e_api_url", lambda: "http://backend")

    assert view.shell_log(42) == [" [LocalExecutor] Granted directories changed, closing Bash session: chat-1#grants:ab12"]
    assert asked == [("http://backend", 42)]
