"""Unit tests: how the chat page's subagent panel is read (no browser; the page answers with scripted readings)."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import pytest

from tests.support import chrome_subagent_panel as panel
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage

_PAGE = cast(McpPage, object())


def _raw(*nodes: tuple[str, bool], spins: bool = False, shown: bool = True) -> dict[str, object]:
    """A page reading: each node is (status, whether the stream announced its start)."""
    return {
        "ready": True,
        "nodes": [
            {"id": f"task-{number}", "status": status, "started": started} for number, (status, started) in enumerate(nodes)
        ],
        "triggerShown": shown,
        "triggerSpins": spins,
    }


_RUNNING = _raw(("running", True), ("running", True), ("running", False), spins=True)
_DONE = _raw(("completed", True), ("completed", True), ("completed", False))


class _Page:
    """Answers each reading with the next scripted one, and the last one for good once the script is used up."""

    def __init__(self, *readings: object) -> None:
        self._readings = readings
        self.reads = 0

    def evaluate(self, page: object, expression: str, *, timeout_sec: float) -> object:
        reading = self._readings[min(self.reads, len(self._readings) - 1)]
        self.reads += 1
        return reading

    @property
    def client(self) -> ChromeMcpClient:
        return cast(ChromeMcpClient, self)


@pytest.fixture(autouse=True)
def _quick_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(panel, "heartbeat_once", lambda: None)
    monkeypatch.setattr(panel, "_POLL_SECONDS", 0.01)


def test_the_panel_counts_running_nodes_announced_starts_and_statuses() -> None:
    reading = panel.read_panel(_Page(_RUNNING).client, _PAGE)

    assert reading.running == 3
    assert reading.announced == 2
    assert reading.statuses == {"running": 3}
    assert reading.trigger_shown
    assert "nodes=3 announced=2" in reading.brief


def test_a_node_the_stream_never_announced_still_counts_as_running_and_not_as_announced() -> None:
    reading = panel.read_panel(_Page(_raw(("running", False))).client, _PAGE)

    assert (reading.running, reading.announced) == (1, 0)


@pytest.mark.parametrize(
    ("raw", "at_rest"),
    [
        (_DONE, True),
        (_raw(("cancelled", True), ("failed", False)), True),
        (_RUNNING, False),
        (_raw(("completed", True), spins=True), False),
        (_raw(("running", False)), False),
    ],
    ids=["all-completed", "cancelled-and-failed", "running", "spinner-without-running-node", "queued-node-running"],
)
def test_the_panel_is_at_rest_when_no_node_runs_and_the_trigger_does_not_spin(raw: dict[str, object], at_rest: bool) -> None:
    assert panel.read_panel(_Page(raw).client, _PAGE).at_rest is at_rest


def test_a_page_without_the_store_reads_as_not_ready_and_is_never_at_rest() -> None:
    reading = panel.read_panel(_Page({"ready": False}).client, _PAGE)

    assert not reading.ready
    assert reading.nodes == ()
    assert not reading.at_rest


def test_a_node_that_is_not_an_object_is_reported_with_what_the_page_sent() -> None:
    with pytest.raises(AssertionError, match="oops"):
        panel.read_panel(_Page({"ready": True, "nodes": ["oops"]}).client, _PAGE)


def test_polling_returns_the_reading_that_met_the_condition_and_the_time_it_took() -> None:
    page = _Page(_RUNNING, _RUNNING, _DONE)

    reading, took = panel.poll_panel(page.client, _PAGE, lambda r: r.at_rest, timeout_sec=5.0)

    assert reading.statuses == {"completed": 3}
    assert took is not None
    assert page.reads == 3


def test_polling_returns_the_last_reading_and_no_time_when_the_condition_never_holds() -> None:
    reading, took = panel.poll_panel(_Page(_RUNNING).client, _PAGE, lambda r: r.at_rest, timeout_sec=0.05)

    assert took is None
    assert reading.running == 3


def _asked_for(calls: int, asked: list[int] | None = None) -> Callable[[], int]:
    """What the page shows of the model's delegations, counted each time the wait looks (``asked`` collects the looks)."""

    def made() -> int:
        if asked is not None:
            asked.append(calls)
        return calls

    return made


def test_the_wait_for_announced_workers_ends_with_the_reading_that_has_them_without_counting_the_models_calls() -> None:
    looks: list[int] = []
    page = _Page(_raw(("running", False)), _RUNNING)

    reading, announced = panel.wait_for_announced_workers(
        page.client, _PAGE, workers=2, made_calls=_asked_for(8, looks), expected_calls=8, timeout_sec=5.0
    )

    assert announced
    assert reading.announced == 2
    assert looks == []


def test_a_turn_in_which_the_model_made_fewer_calls_than_asked_does_not_count_when_the_workers_never_came() -> None:
    reading, announced = panel.wait_for_announced_workers(
        _Page(_RUNNING).client, _PAGE, workers=5, made_calls=_asked_for(1), expected_calls=8, timeout_sec=0.05
    )

    assert not announced
    assert reading.announced == 2


def test_a_turn_in_which_the_model_made_every_call_fails_with_the_last_reading_when_the_workers_never_came() -> None:
    expected = r"all 8 delegations were made, yet 5 workers were not announced.*last reading ready=True nodes=3"
    with pytest.raises(AssertionError, match=expected):
        panel.wait_for_announced_workers(
            _Page(_RUNNING).client, _PAGE, workers=5, made_calls=_asked_for(8), expected_calls=8, timeout_sec=0.0
        )


def test_the_updates_the_page_received_are_read_with_the_statuses_of_each_tree_and_when_it_came() -> None:
    page = _Page(
        [
            {"pageMs": 1200, "tree": ["running", "running", "running"]},
            {"pageMs": 1900, "tree": None},
            {"pageMs": 31800, "tree": ["completed", "completed", "cancelled"]},
        ]
    )

    updates = panel.read_updates(page.client, _PAGE)

    assert updates.trees == (("running", "running", "running"), None, ("completed", "completed", "cancelled"))
    assert updates.page_ms == (1200, 1900, 31800)
    assert updates.count == 3
    assert updates.brief == "3 events at page ms [1200, 1900, 31800], last tree {'completed': 2, 'cancelled': 1}"


def test_a_page_that_received_no_update_says_so() -> None:
    updates = panel.read_updates(_Page([]).client, _PAGE)

    assert updates.count == 0
    assert updates.brief == "0 events at page ms [], last tree None"


@pytest.mark.parametrize(
    "entry",
    ["oops", {"pageMs": 5, "tree": "oops"}, {"pageMs": "5", "tree": []}],
    ids=["not-an-object", "tree-not-a-list", "clock-not-a-number"],
)
def test_an_update_that_is_not_a_clock_and_a_list_of_statuses_is_reported_with_what_the_page_sent(entry: object) -> None:
    with pytest.raises(AssertionError, match="oops|'5'"):
        panel.read_updates(_Page([entry]).client, _PAGE)
