"""Chrome LIVE E2E: on the approval card what the user rewrites is what runs, and what the user leaves alone stays as sent.

Real business flow, no API shortcut for the decision:

    user sends a message -> the model calls the bash tool -> the run parks behind the approval card
    -> user presses Edit, rewrites the command in the card's field and presses the confirm button
    -> the page sends an edit decision with the arguments as the form holds them -> the tool runs those, not the call the model made
    -> the skill's hooks, which see every bash call before and after it runs, recorded the first call with its output.

The first test runs a live model. The others script the model's one call, because a live model drops or rewrites the invisible
characters it is asked to copy and does not send a call of an exact shape on request, and the browser, the server, the agent and
the tool stay real. Three of them send a ``reason`` argument with zero-width non-joiners inside a Persian sentence. The form
writes each invisible character out (``\\u{200C}``); the edit sends that text back for the field the user did not touch, and the
plain approval sends nothing back, yet the tool gets the model's own text in both, which the hooks' record shows; a field the user
does rewrite runs as the user wrote it. One sends a command with an API key in it: the card shows the key masked and the page holds
no trace of it, yet after an edit of another argument the tool gets the command with the real key. One sends a command of two
lines, a number and a boolean beside the reason: the edit view lists all four, keeps the two-line command in a multi-line box, and a
number the user rewrites reaches the tool as a number. The last two send twelve arguments, one of them an empty optional: the edit
view lists every one in a box that fits a desktop, a phone and a 320 px screen, the empty one stays empty, a number typed as text is
refused with the form's notice and nothing runs, and once the number is a number the tool gets it as one.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_approval_edit_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path

import pytest

from tests.support.chrome_approval_edit_form import (
    confirm_edit,
    edit_view_fields,
    edit_view_overflows,
    field_value,
    open_edit_view,
    page_text,
    refusal,
    rewrite_field,
)
from tests.support.chrome_approval_turn import APPROVAL_PROBE_URL, SHORT_ANSWER, bash_request, run_one_turn
from tests.support.chrome_mcp_e2e import SCREENS, ChromeMcpClient, McpPage, Viewport, emulated_viewport, get_e2e_api_url
from tests.support.chrome_skill_hooks_approval import (
    approve_cards_until_reply,
    describe_unanswered_resume,
    wait_for_approval_card,
)
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, COMMAND_OUTPUT, DONE_TOKEN, SkillChat, recording_hooks
from tests.support.chrome_skill_hooks_observe import wait_for_file
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.fake_secrets import openai_style_key
from tests.support.scripted_tool_call_model import ScriptedToolCallModel

_REWRITTEN_COMMAND = f"echo {COMMAND_OUTPUT}"
_ZWNJ = "\u200c"
# "Books and magazines I read" in Persian, with a zero-width non-joiner inside three of its words.
_PERSIAN_SENTENCE = (
    "\u06a9\u062a\u0627\u0628\u200c\u0647\u0627 \u0648 \u0645\u062c\u0644\u0647\u200c\u0647\u0627 "
    "\u0631\u0627 \u0645\u06cc\u200c\u062e\u0648\u0627\u0646\u0645"
)
_PERSIAN_SENTENCE_ON_THE_CARD = _PERSIAN_SENTENCE.replace(_ZWNJ, "\\u{200C}")
_MODELS_COMMAND = f"curl -sS {APPROVAL_PROBE_URL}"
_REWRITTEN_REASON = "Checking that the probe port refuses the connection."
_SECOND_LINE = "SECOND-LINE-RAN"
_TWO_LINE_COMMAND = f"{_MODELS_COMMAND}\necho {_SECOND_LINE}"
_PLAIN_REASON = "Probe the refused port, then say so."
_MODELS_TIMEOUT = 30
_REWRITTEN_TIMEOUT = 45
# The masking rule keeps a key's head and tail on the card, so the key is long and random enough to be one.
_API_KEY = openai_style_key("proj-test-" + "Zq9" * 8 + "1234")
_COMMAND_WITH_A_KEY = f"API_KEY={_API_KEY} {_MODELS_COMMAND}"
_NOTES = {f"note_{number}": f"value {number}" for number in range(1, 8)}
_TWELVE_ARGUMENTS = {"command", "reason", "timeout", "yield_after_seconds", "run_in_background", *_NOTES}
_SCREEN_SIZES = [pytest.param(size, id=name) for name, size in SCREENS]

_Watch = Callable[[ChromeMcpClient, McpPage, SkillChat, str], None]


def _approve_until_the_run_answers(client: ChromeMcpClient, page: McpPage, probe: SkillChat) -> None:
    """Approve the card the run parks behind, and any it parks behind next, until it answers.

    The edit view has no Approve button, so after a confirm this only waits for the run to move on.
    """
    try:
        approve_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)
    except AssertionError as failure:
        pytest.fail(describe_unanswered_resume(failure, client, page, probe, log_offset=probe.log_offset))


def _rewrite_an_argument(argument: str, text: str, check_form: Callable[[ChromeMcpClient, McpPage], None]) -> _Watch:
    """What the user does at the card: Edit, read the form, put ``text`` in the field of ``argument``, confirm."""

    def watch(client: ChromeMcpClient, page: McpPage, probe: SkillChat, _chat_url: str) -> None:
        wait_for_approval_card(client, page)
        open_edit_view(client, page)
        check_form(client, page)
        rewrite_field(client, page, argument, text)
        confirm_edit(client, page)
        _approve_until_the_run_answers(client, page, probe)

    return watch


def _approve_the_card(client: ChromeMcpClient, page: McpPage, probe: SkillChat, _chat_url: str) -> None:
    """What the user does at the card: press Approve."""
    wait_for_approval_card(client, page)
    _approve_until_the_run_answers(client, page, probe)


def _first_bash_call(probe: SkillChat) -> tuple[dict[str, object], str]:
    """The arguments of the first bash call the hooks saw, and its output once it has run.

    A model that calls the tool again afterwards only adds lines, so the first one is the call the card parked.
    """
    wait_for_file(probe.out / "post_tool_calls.log", api_url=get_e2e_api_url())
    calls = [json.loads(line) for line in (probe.out / "pre_tool_calls.log").read_text(encoding="utf-8").splitlines()]
    results = [json.loads(line) for line in (probe.out / "post_tool_calls.log").read_text(encoding="utf-8").splitlines()]
    print(
        f"E2E_BASH_CALLS: before={[call.get('tool_input') for call in calls]} after={[str(r.get('tool_output'))[:160] for r in results]}"
    )
    assert calls[0].get("tool_name") == BASH_TOOL, calls[0]
    tool_input = calls[0].get("tool_input")
    assert isinstance(tool_input, dict), calls[0]
    return tool_input, str(results[0].get("tool_output"))


def _rewritten_call_ran(probe: SkillChat) -> dict[str, object]:
    """The arguments of the first bash call, which must be the rewritten command and must have run."""
    tool_input, output = _first_bash_call(probe)
    ran = str(tool_input.get("command"))
    assert COMMAND_OUTPUT in ran and APPROVAL_PROBE_URL not in ran, (
        f"the first bash call is not the rewritten command: {tool_input}"
    )
    assert COMMAND_OUTPUT in output, f"the rewritten command did not run: {output}"
    return tool_input


def _model_that_writes_persian_in_its_reason() -> ScriptedToolCallModel:
    """A model whose one bash call has the Persian sentence, invisible characters included, as its ``reason``."""
    call: dict[str, object] = {"command": _MODELS_COMMAND, "reason": _PERSIAN_SENTENCE}
    return ScriptedToolCallModel(BASH_TOOL, call, answer=lambda _tool_text: DONE_TOKEN)


def _model_that_calls_with_a_number_and_a_boolean() -> ScriptedToolCallModel:
    """A model whose one bash call has a command of two lines, a number and a boolean beside its reason."""
    call: dict[str, object] = {
        "command": _TWO_LINE_COMMAND,
        "reason": _PLAIN_REASON,
        "timeout": _MODELS_TIMEOUT,
        "run_in_background": False,
    }
    return ScriptedToolCallModel(BASH_TOOL, call, answer=lambda _tool_text: DONE_TOKEN)


def _model_that_calls_with_a_key_in_its_command() -> ScriptedToolCallModel:
    """A model whose one bash call has an API key in its command."""
    call: dict[str, object] = {"command": _COMMAND_WITH_A_KEY, "reason": _PLAIN_REASON}
    return ScriptedToolCallModel(BASH_TOOL, call, answer=lambda _tool_text: DONE_TOKEN)


def _model_that_calls_with_twelve_arguments() -> ScriptedToolCallModel:
    """A model whose one bash call has twelve arguments, a number, a boolean and an empty optional among them."""
    call: dict[str, object] = {
        "command": _TWO_LINE_COMMAND,
        "reason": _PLAIN_REASON,
        "timeout": _MODELS_TIMEOUT,
        "yield_after_seconds": None,
        "run_in_background": False,
        **_NOTES,
    }
    return ScriptedToolCallModel(BASH_TOOL, call, answer=lambda _tool_text: DONE_TOKEN)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_command_rewritten_on_the_approval_card_is_the_one_that_runs(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    def the_command_is_the_models(client: ChromeMcpClient, page: McpPage) -> None:
        shown = field_value(client, page, "command")
        assert APPROVAL_PROBE_URL in shown, f"the edit field does not hold the command the model called: {shown!r}"

    probe = run_one_turn(
        tmp_path,
        e2e_resource_ledger,
        "editcard",
        bash_request(SHORT_ANSWER),
        _rewrite_an_argument("command", _REWRITTEN_COMMAND, the_command_is_the_models),
        hooks_for=recording_hooks,
    )
    _rewritten_call_ran(probe)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_an_argument_with_an_invisible_character_reaches_the_tool_as_sent_after_an_edit_of_another(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    def the_reason_is_written_out(client: ChromeMcpClient, page: McpPage) -> None:
        shown = field_value(client, page, "reason")
        assert shown == _PERSIAN_SENTENCE_ON_THE_CARD, f"the form must write every invisible character out: {shown!r}"

    with _model_that_writes_persian_in_its_reason():
        probe = run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "editkeep",
            "Run the command.",
            _rewrite_an_argument("command", _REWRITTEN_COMMAND, the_reason_is_written_out),
            hooks_for=recording_hooks,
        )
    # The user changed the command only: the reason went back through the page as the text the form showed, yet the tool got
    # the model's own text, every invisible character in it included.
    assert _rewritten_call_ran(probe).get("reason") == _PERSIAN_SENTENCE


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_an_argument_with_an_invisible_character_reaches_the_tool_as_sent_when_the_user_approves(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    with _model_that_writes_persian_in_its_reason():
        probe = run_one_turn(
            tmp_path, e2e_resource_ledger, "approvekeep", "Run the command.", _approve_the_card, hooks_for=recording_hooks
        )
    # A plain approval sends no argument back: what runs is the call the model made, character for character.
    tool_input, _output = _first_bash_call(probe)
    assert tool_input.get("command") == _MODELS_COMMAND
    assert tool_input.get("reason") == _PERSIAN_SENTENCE


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_an_argument_with_an_invisible_character_that_the_user_rewrites_runs_as_rewritten(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    def the_reason_is_written_out(client: ChromeMcpClient, page: McpPage) -> None:
        shown = field_value(client, page, "reason")
        assert shown == _PERSIAN_SENTENCE_ON_THE_CARD, f"the form must write every invisible character out: {shown!r}"

    with _model_that_writes_persian_in_its_reason():
        probe = run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "editown",
            "Run the command.",
            _rewrite_an_argument("reason", _REWRITTEN_REASON, the_reason_is_written_out),
            hooks_for=recording_hooks,
        )
    # The user rewrote the field the invisible characters were in: what runs is the text the user put there, not the model's
    # original put back, and the command the user left alone is the model's.
    tool_input, _output = _first_bash_call(probe)
    assert tool_input.get("reason") == _REWRITTEN_REASON
    assert tool_input.get("command") == _MODELS_COMMAND


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_call_is_listed_whole_and_a_number_the_user_rewrites_stays_a_number(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    def every_argument_is_listed_as_the_model_sent_it(client: ChromeMcpClient, page: McpPage) -> None:
        listed = edit_view_fields(client, page)
        assert listed == {
            "command": ("textarea", _TWO_LINE_COMMAND),
            "reason": ("input", _PLAIN_REASON),
            "timeout": ("input", str(_MODELS_TIMEOUT)),
            "run_in_background": ("input", "false"),
        }, f"the edit view must list every argument, a text with a line break in a multi-line box: {listed!r}"

    with _model_that_calls_with_a_number_and_a_boolean():
        probe = run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "editnumber",
            "Run the command.",
            _rewrite_an_argument("timeout", str(_REWRITTEN_TIMEOUT), every_argument_is_listed_as_the_model_sent_it),
            hooks_for=recording_hooks,
        )
    # The user rewrote the number only: it reaches the tool as a number, not as the text typed, and every other argument
    # arrives as the model sent it, the line break in the command and the boolean included.
    tool_input, output = _first_bash_call(probe)
    assert tool_input.get("timeout") == _REWRITTEN_TIMEOUT
    assert type(tool_input["timeout"]) is int, tool_input
    assert tool_input.get("run_in_background") is False, tool_input
    assert tool_input.get("command") == _TWO_LINE_COMMAND
    assert tool_input.get("reason") == _PLAIN_REASON
    assert _SECOND_LINE in output, f"the second line of the command did not run: {output}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_key_the_card_masks_runs_unmasked_after_an_edit_of_another_argument(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    def the_page_holds_the_command_masked(client: ChromeMcpClient, page: McpPage) -> None:
        shown = field_value(client, page, "command")
        assert shown != _COMMAND_WITH_A_KEY and shown.startswith("API_KEY=") and shown.endswith(_MODELS_COMMAND), (
            f"the form must show the command with its key masked: {shown!r}"
        )
        assert _API_KEY not in page_text(client, page), "the key is on the page"

    with _model_that_calls_with_a_key_in_its_command():
        probe = run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "editmask",
            "Run the command.",
            _rewrite_an_argument("reason", _REWRITTEN_REASON, the_page_holds_the_command_masked),
            hooks_for=recording_hooks,
        )
    # The page never held the key, so the command it sent back was the masked one; the key the tool got came from the server.
    tool_input, _output = _first_bash_call(probe)
    assert tool_input.get("reason") == _REWRITTEN_REASON
    assert tool_input.get("command") == _COMMAND_WITH_A_KEY


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_number_typed_as_text_is_refused_and_the_empty_optional_beside_it_stays_empty(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    def listed_refused_then_corrected(client: ChromeMcpClient, page: McpPage, probe: SkillChat, _chat_url: str) -> None:
        wait_for_approval_card(client, page)
        open_edit_view(client, page)
        listed = edit_view_fields(client, page)
        # The form puts the command ahead of the rest and lists every other argument the call carries, none dropped.
        assert next(iter(listed)) == "command" and set(listed) == _TWELVE_ARGUMENTS and len(listed) == len(_TWELVE_ARGUMENTS), (
            list(listed)
        )
        assert listed["command"] == ("textarea", _TWO_LINE_COMMAND), listed["command"]
        assert listed["yield_after_seconds"] == ("input", ""), f"an optional the model sent empty is an empty box: {listed}"
        rewrite_field(client, page, "timeout", "abc")
        confirm_edit(client, page)
        refused, notice = refusal(client, page)
        assert refused == ["timeout"] and "timeout" in notice, (
            f"the form must refuse the number typed as text: {refused} {notice!r}"
        )
        assert not (probe.out / "pre_tool_calls.log").exists(), "a refused edit must not run the call"
        rewrite_field(client, page, "timeout", str(_REWRITTEN_TIMEOUT))
        confirm_edit(client, page)
        _approve_until_the_run_answers(client, page, probe)

    with _model_that_calls_with_twelve_arguments():
        probe = run_one_turn(
            tmp_path,
            e2e_resource_ledger,
            "editrefuse",
            "Run the command.",
            listed_refused_then_corrected,
            hooks_for=recording_hooks,
        )
    # The empty optional went back as it came, not as the empty text its box held: a text there would fail the tool's own check.
    tool_input, output = _first_bash_call(probe)
    assert tool_input.get("timeout") == _REWRITTEN_TIMEOUT and type(tool_input["timeout"]) is int, tool_input
    assert "yield_after_seconds" in tool_input and tool_input["yield_after_seconds"] is None, tool_input
    assert _SECOND_LINE in output, f"the call did not run: {output}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("viewport", _SCREEN_SIZES)
def test_the_edit_view_of_a_call_of_twelve_arguments_fits_the_screen_and_runs_the_rewrite(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, viewport: Viewport | None
) -> None:
    def at_the_screen(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        wait_for_approval_card(client, page)
        # A pinned size reloads the chat; the parked run brings its card back to the page laid out for that size.
        with emulated_viewport(client, page, viewport, page_url=chat_url) if viewport else nullcontext():
            wait_for_approval_card(client, page)
            open_edit_view(client, page)
            problems = edit_view_overflows(client, page)
            assert not problems, f"the edit view does not fit the {viewport or 'desktop'} screen: {problems}"
            rewrite_field(client, page, "timeout", str(_REWRITTEN_TIMEOUT))
            confirm_edit(client, page)
            _approve_until_the_run_answers(client, page, probe)

    with _model_that_calls_with_twelve_arguments():
        probe = run_one_turn(
            tmp_path, e2e_resource_ledger, "editscreen", "Run the command.", at_the_screen, hooks_for=recording_hooks
        )
    tool_input, output = _first_bash_call(probe)
    assert tool_input.get("timeout") == _REWRITTEN_TIMEOUT and type(tool_input["timeout"]) is int, tool_input
    assert _SECOND_LINE in output, f"the call did not run: {output}"
