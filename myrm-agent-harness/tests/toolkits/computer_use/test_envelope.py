"""Unit tests for IntentEnvelopeSpec and check_envelope_action: the app boundary, the step budget and system dialogs."""

from myrm_agent_harness.toolkits.computer_use.envelope import (
    IntentEnvelopeSpec,
    WindowHierarchyContext,
    check_envelope_action,
)


def test_envelope_allows_authorized_apps() -> None:
    envelope = IntentEnvelopeSpec(
        task_id="task_123",
        allowed_app_names=("Microsoft Excel", "WeChat"),
        allowed_app_ids=("com.microsoft.Excel", "com.tencent.xinWeChat"),
        max_actions=20,
        used_actions=5,
    )
    window = WindowHierarchyContext(
        app_name="Microsoft Excel",
        app_id="com.microsoft.Excel",
        window_title="Q3_Sales.xlsx",
    )
    result = check_envelope_action(envelope=envelope, window=window)
    assert result.allowed is True
    assert result.reason == "ok"


def test_envelope_blocks_out_of_boundary_apps() -> None:
    envelope = IntentEnvelopeSpec(
        task_id="task_123",
        allowed_app_names=("Microsoft Excel",),
        allowed_app_ids=("com.microsoft.Excel",),
        max_actions=20,
        used_actions=5,
    )
    window = WindowHierarchyContext(
        app_name="Terminal",
        app_id="com.apple.Terminal",
        window_title="zsh",
    )
    result = check_envelope_action(envelope=envelope, window=window)
    assert result.allowed is False
    assert result.reason == "out_of_boundary"
    assert "outside envelope" in result.detail


def test_envelope_blocks_exhausted_budget() -> None:
    envelope = IntentEnvelopeSpec(
        task_id="task_123",
        allowed_app_names=("Microsoft Excel",),
        allowed_app_ids=("com.microsoft.Excel",),
        max_actions=10,
        used_actions=10,
    )
    window = WindowHierarchyContext(
        app_name="Microsoft Excel",
        app_id="com.microsoft.Excel",
        window_title="Q3_Sales.xlsx",
    )
    result = check_envelope_action(envelope=envelope, window=window)
    assert result.allowed is False
    assert result.reason == "budget_exhausted"


def test_envelope_system_modal_trust_inheritance() -> None:
    envelope = IntentEnvelopeSpec(
        task_id="task_123",
        allowed_app_names=("Google Chrome",),
        allowed_app_ids=("com.google.Chrome",),
        allow_system_dialogs=True,
    )
    modal_window_trusted = WindowHierarchyContext(
        app_name="Open and Save Panel Service",
        app_id="com.apple.appkit.xpc.openandsavepanelservice",
        parent_app_id="com.google.Chrome",
        is_system_dialog=True,
    )
    res_trusted = check_envelope_action(envelope=envelope, window=modal_window_trusted)
    assert res_trusted.allowed is True
    assert res_trusted.reason == "ok"

    modal_window_untrusted = WindowHierarchyContext(
        app_name="Open and Save Panel Service",
        app_id="com.apple.appkit.xpc.openandsavepanelservice",
        parent_app_id="com.apple.Terminal",
        is_system_dialog=True,
    )
    res_untrusted = check_envelope_action(envelope=envelope, window=modal_window_untrusted)
    assert res_untrusted.allowed is False
    assert res_untrusted.reason == "system_dialog_parent_untrusted"


def test_envelope_blocks_short_process_name_spoofing() -> None:
    envelope = IntentEnvelopeSpec(
        task_id="task_spoof_1",
        allowed_app_names=("visual studio code",),
        allowed_app_ids=(),
    )
    # Process 'su' is a substring of 'visual studio code' but should never be allowed
    window_su = WindowHierarchyContext(
        app_name="su",
        app_id="su",
    )
    result_su = check_envelope_action(envelope=envelope, window=window_su)
    assert result_su.allowed is False
    assert result_su.reason == "out_of_boundary"

    # Authorized app with case-insensitive matching
    window_vscode = WindowHierarchyContext(
        app_name="Visual Studio Code",
        app_id="",
    )
    result_vscode = check_envelope_action(envelope=envelope, window=window_vscode)
    assert result_vscode.allowed is True
    assert result_vscode.reason == "ok"


def test_envelope_allows_an_authorized_app_id_whatever_the_window_calls_itself() -> None:
    envelope = IntentEnvelopeSpec(task_id="task_id_match", allowed_app_ids=("com.microsoft.Excel",))
    window = WindowHierarchyContext(app_name="Spreadsheet", app_id="COM.Microsoft.excel")
    result = check_envelope_action(envelope=envelope, window=window)
    assert result.allowed is True
    assert result.reason == "ok"


def test_envelope_matches_a_whole_word_of_the_allowed_name_but_not_a_longer_word() -> None:
    envelope = IntentEnvelopeSpec(task_id="task_word", allowed_app_names=("excel",))

    inside = check_envelope_action(envelope=envelope, window=WindowHierarchyContext(app_name="Microsoft Excel"))
    assert inside.allowed is True
    assert inside.reason == "ok"

    longer = check_envelope_action(envelope=envelope, window=WindowHierarchyContext(app_name="Excelsior"))
    assert longer.allowed is False
    assert longer.reason == "out_of_boundary"


def test_remaining_budget_counts_down_and_stops_at_zero() -> None:
    envelope = IntentEnvelopeSpec(task_id="task_budget", max_actions=10, used_actions=4)
    assert envelope.remaining_budget() == 6

    envelope.used_actions = 12
    assert envelope.remaining_budget() == 0
    assert envelope.is_budget_exhausted() is True
