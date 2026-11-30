"""What one delegated turn amounted to: the closing words, the tokens, the failure, the line to show while it runs."""

from __future__ import annotations

from app.services.kanban.task_runner.external.fold import TurnFold

_TOOL = "delegation_claude_tool"


def _message(text: str) -> dict[str, object]:
    return {"type": "message", "data": text}


def _tool_started(line: str) -> dict[str, object]:
    return {"type": "tasks_steps", "step_key": _TOOL, "tool_name": "delegate:claude", "data": [{"text": line}]}


def _tool_finished(line: str) -> dict[str, object]:
    return {**_tool_started(line), "status": "completed"}


def _usage(**tokens: int) -> dict[str, object]:
    return {"type": "token_usage", "data": {"source": "delegate:claude", **tokens}}


def _fold(*events: dict[str, object]) -> TurnFold:
    fold = TurnFold()
    for event in events:
        fold.add(event)
    return fold


def test_the_summary_is_what_the_agent_said_after_its_last_tool_call() -> None:
    fold = _fold(
        _message("I'll start by reading the file. "),
        _tool_started("claude: Read"),
        _tool_finished("claude: Read"),
        _message("Now the edit. "),
        _tool_started("claude: Edit"),
        _message("Done: "),
        _message("fixed the bug."),
    )

    assert fold.summary == "Done: fixed the bug."


def test_a_turn_that_used_no_tool_is_all_answer() -> None:
    assert _fold(_message("Hello "), _message("there")).summary == "Hello there"


def test_a_turn_that_closed_with_a_tool_call_falls_back_to_everything_it_said() -> None:
    fold = _fold(_message("Working on it."), _tool_started("claude: Bash"), _tool_finished("claude: Bash"))

    assert fold.summary == "Working on it."


def test_a_finished_tool_call_does_not_cut_the_closing_words() -> None:
    fold = _fold(_tool_started("claude: Edit"), _message("Almost done. "), _tool_finished("claude: Edit"), _message("All set."))

    assert fold.summary == "Almost done. All set."


def test_a_status_line_is_not_a_tool_call() -> None:
    status = {"type": "tasks_steps", "step_key": "delegation_claude_status", "tool_name": "delegate:claude", "data": []}

    assert _fold(_message("Closing "), status, _message("words")).summary == "Closing words"


def test_a_turn_that_said_nothing_has_an_empty_summary() -> None:
    assert _fold().summary == ""


def test_usage_adds_up_over_the_events_of_the_turn() -> None:
    fold = _fold(
        _usage(input_tokens=10, output_tokens=4, total_tokens=14),
        _usage(input_tokens=3, output_tokens=2, total_tokens=5),
    )

    assert fold.usage == {"input_tokens": 13, "output_tokens": 6, "total_tokens": 19}


def test_a_turn_that_reported_no_tokens_has_no_usage() -> None:
    assert _fold(_message("hi")).usage is None


def test_usage_values_that_are_not_counts_are_ignored() -> None:
    fold = _fold(_usage(input_tokens=True, output_tokens=-3, total_tokens=7))  # type: ignore[arg-type]

    assert fold.usage == {"input_tokens": 0, "output_tokens": 0, "total_tokens": 7}


def test_an_error_event_is_the_failure_of_the_turn_with_the_kind_of_its_guidance() -> None:
    guidance = {
        "type": "error",
        "data": "Claude is not signed in",
        "diagnostic_result": {"error_type": "external_agent_auth_subscription"},
    }

    error = _fold(guidance).error

    assert error is not None
    assert (error.message, error.kind) == ("Claude is not signed in", "auth_subscription")


def test_an_error_without_guidance_has_no_kind() -> None:
    error = _fold({"type": "error", "data": "the CLI crashed"}).error

    assert error is not None
    assert (error.message, error.kind) == ("the CLI crashed", None)


def test_an_error_with_no_words_still_says_something() -> None:
    error = _fold({"type": "error", "data": ""}).error

    assert error is not None
    assert error.message == "Unknown error"


def test_a_cancelled_event_marks_the_turn_cancelled() -> None:
    fold = _fold({"type": "cancelled"})

    assert fold.cancelled is True
    assert _fold(_message("x")).cancelled is False


def test_the_notice_that_the_agent_was_not_given_the_further_folders_is_noted() -> None:
    notice = {"type": "tasks_steps", "step_key": "delegation_gemini_roots_not_attached", "status": "completed", "data": []}

    assert _fold(notice).roots_withheld is True
    assert _fold(_message("x"), _tool_started("claude: Read — a.py")).roots_withheld is False


def test_the_notice_is_noted_whatever_comes_after_it() -> None:
    notice = {"type": "tasks_steps", "step_key": "delegation_gemini_roots_not_attached", "status": "completed", "data": []}

    assert _fold(notice, _tool_finished("gemini: Read — a.py"), _message("done")).roots_withheld is True


def test_a_notice_that_is_not_about_the_further_folders_is_not_mistaken_for_it() -> None:
    other = {"type": "tasks_steps", "step_key": "delegation_gemini_images_not_sent", "status": "completed", "data": []}

    assert _fold(other).roots_withheld is False


def test_the_first_tool_line_is_shown_at_once_and_a_new_one_only_after_the_interval() -> None:
    fold = _fold(_tool_started("claude: Read — a.py"))
    assert fold.take_progress(100.0) == "claude: Read — a.py"

    fold.add(_tool_started("claude: Edit — a.py"))
    assert fold.take_progress(102.0) is None
    assert fold.take_progress(105.0) == "claude: Edit — a.py"


def test_a_line_already_shown_is_not_shown_again() -> None:
    fold = _fold(_tool_started("claude: Read"))
    assert fold.take_progress(0.0) == "claude: Read"

    assert fold.take_progress(60.0) is None


def test_a_long_tool_line_is_cut_for_the_card() -> None:
    fold = _fold(_tool_started("claude: Bash — " + "x" * 400))

    note = fold.take_progress(0.0)

    assert note is not None
    assert len(note) == 160
    assert note.endswith("…")
