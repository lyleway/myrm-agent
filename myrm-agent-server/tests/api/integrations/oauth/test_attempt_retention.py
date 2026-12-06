"""How long the MCP and Google flows keep an authorization attempt when they trim a crowded table.

An attempt that has not ended, and the success that ended one, survive the trim for ten minutes: for as long a repeat of
the redirect still gets the success page, and a redirect still finds its attempt. After ten minutes the trim removes them,
and the skill flags a Google success carries leave with it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from app.api.integrations.oauth import google_workspace_flow as google_flow
from app.api.integrations.oauth import mcp as mcp_flow


@dataclass(frozen=True)
class _Flow:
    trim: Callable[[], None]
    pending: dict[str, dict[str, str]]
    finished: dict[str, float]
    crowded: int  # entries that make a table count as crowded


@pytest.fixture(params=["mcp", "google"])
def flow(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> _Flow:
    """One flow's tables, emptied for the test and put back after it."""
    pending: dict[str, dict[str, str]] = {}
    finished: dict[str, float] = {}
    if request.param == "mcp":
        monkeypatch.setattr(mcp_flow, "_pending_auth", pending)
        monkeypatch.setattr(mcp_flow, "_successful_auth", finished)
        return _Flow(mcp_flow._evict_expired_pending, pending, finished, mcp_flow._MAX_PENDING + 1)
    monkeypatch.setattr(google_flow, "pending_auth", pending)
    monkeypatch.setattr(google_flow, "successful_auth", finished)
    return _Flow(google_flow.evict_expired_pending, pending, finished, google_flow._MAX_PENDING + 1)


_AGE = pytest.mark.parametrize(
    ("age_seconds", "kept"),
    [(590, True), (610, False)],
    ids=["inside-ten-minutes", "past-ten-minutes"],
)


@_AGE
def test_a_crowded_table_keeps_an_attempt_that_has_not_ended_for_ten_minutes(flow: _Flow, age_seconds: int, kept: bool) -> None:
    started = str(time.time() - age_seconds)
    flow.pending.update({f"state-{n}": {"created_at": started} for n in range(flow.crowded)})

    flow.trim()

    assert bool(flow.pending) is kept


@_AGE
def test_a_crowded_table_keeps_a_success_for_ten_minutes(flow: _Flow, age_seconds: int, kept: bool) -> None:
    finished_at = time.time() - age_seconds
    flow.finished.update({f"state-{n}": finished_at for n in range(flow.crowded)})

    flow.trim()

    assert bool(flow.finished) is kept


@_AGE
def test_a_crowded_google_table_keeps_the_skill_flags_of_a_success_for_as_long_as_the_success(
    monkeypatch: pytest.MonkeyPatch, age_seconds: int, kept: bool
) -> None:
    finished_at = time.time() - age_seconds
    finished = {f"state-{n}": finished_at for n in range(google_flow._MAX_PENDING + 1)}
    skill_flags = {state: {"skill_auto_enabled": True, "skill_was_user_disabled": False} for state in finished}
    monkeypatch.setattr(google_flow, "successful_auth", finished)
    monkeypatch.setattr(google_flow, "successful_auth_meta", skill_flags)

    google_flow.evict_expired_pending()

    assert bool(skill_flags) is kept
