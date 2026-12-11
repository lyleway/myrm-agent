"""The tool calls of a turn as the agent's notifications build them up: a request is judged by what its call said first."""

from __future__ import annotations

from acp.schema import ToolCallLocation, ToolCallProgress, ToolCallStart, ToolCallUpdate, ToolKind

from myrm_agent_harness.toolkits.acp.runtime.acp.tool_calls import _CAPACITY, ToolCallLedger, as_tool_call_update


def _started(call_id: str, kind: ToolKind = "edit") -> ToolCallUpdate:
    return as_tool_call_update(ToolCallStart(tool_call_id=call_id, title=f"call {call_id}", kind=kind))


class TestANotificationAmountsToWhatItSets:
    def test_only_the_fields_a_notification_sets_are_in_its_update(self) -> None:
        update = as_tool_call_update(ToolCallProgress(tool_call_id="t1", status="completed"))

        assert update.model_fields_set == {"tool_call_id", "status"}

    def test_the_kind_and_the_files_of_a_started_call_are_kept_from_the_start(self) -> None:
        start = ToolCallStart(
            tool_call_id="t1", title="write", kind="edit", locations=[ToolCallLocation(path="/ws/a.txt")]
        )

        update = as_tool_call_update(start)

        assert (update.kind, update.locations, update.title) == ("edit", start.locations, "write")


class TestTheLedgerMergesByCallId:
    def test_a_later_notification_changes_only_the_fields_it_sets(self) -> None:
        ledger = ToolCallLedger()
        ledger.record(_started("t1"))

        merged = ledger.record(as_tool_call_update(ToolCallProgress(tool_call_id="t1", status="completed")))

        assert (merged.kind, merged.title, merged.status) == ("edit", "call t1", "completed")

    def test_a_request_that_omits_what_the_call_said_is_completed_from_it(self) -> None:
        ledger = ToolCallLedger()
        ledger.record(_started("t1", kind="delete"))

        completed = ledger.complete(ToolCallUpdate(tool_call_id="t1"))

        assert (completed.kind, completed.title) == ("delete", "call t1")

    def test_a_request_field_it_sets_overrides_what_the_call_said(self) -> None:
        ledger = ToolCallLedger()
        ledger.record(_started("t1", kind="edit"))

        completed = ledger.complete(ToolCallUpdate(tool_call_id="t1", kind="move"))

        assert completed.kind == "move"

    def test_a_request_for_a_call_the_ledger_does_not_know_is_judged_as_it_is(self) -> None:
        request = ToolCallUpdate(tool_call_id="unknown", kind="edit")

        assert ToolCallLedger().complete(request) is request

    def test_a_new_turn_forgets_every_call(self) -> None:
        ledger = ToolCallLedger()
        ledger.record(_started("t1"))

        ledger.begin_turn()

        assert ledger.complete(ToolCallUpdate(tool_call_id="t1")).kind is None


class TestTheLedgerIsBounded:
    def test_the_oldest_call_is_forgotten_once_the_capacity_is_exceeded(self) -> None:
        ledger = ToolCallLedger()
        for index in range(_CAPACITY + 1):
            ledger.record(_started(str(index)))

        assert ledger.complete(ToolCallUpdate(tool_call_id="0")).title is None
        assert ledger.complete(ToolCallUpdate(tool_call_id="1")).title == "call 1"

    def test_a_call_still_in_progress_is_kept_longest(self) -> None:
        ledger = ToolCallLedger()
        for index in range(_CAPACITY):
            ledger.record(_started(str(index)))
        ledger.record(as_tool_call_update(ToolCallProgress(tool_call_id="0", status="in_progress")))

        ledger.record(_started("new"))

        assert ledger.complete(ToolCallUpdate(tool_call_id="0")).title == "call 0"
        assert ledger.complete(ToolCallUpdate(tool_call_id="1")).title is None
