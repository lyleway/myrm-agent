"""Credential-class taints persist across the runs of a session, and only of that session.

The server runs every turn, an approval resume included, as an asyncio task of its own, so each run below opens the way
the server opens it: a task (a copy of the context, discarded with the run), the approval session bound, then the
run's guards reset. A test that crosses the run boundary inside one context would pass on a ContextVar and still fail
in production.
"""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Callable

import pytest

from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards
from myrm_agent_harness.agent.middlewares._session_context import set_approval_session
from myrm_agent_harness.agent.security.guards import taint_tracker
from myrm_agent_harness.agent.security.guards.taint_tracker import (
    TaintLabel,
    TaintTracker,
    get_taint_tracker,
    reset_taint_session,
)

SESSION = "chat-session-1"


async def _run[T](
    session_key: str,
    body: Callable[[TaintTracker], T],
    *,
    is_resume: bool = False,
    unattended: bool = False,
) -> T:
    """One agent run as the server opens it, in a task of its own."""

    async def opened() -> T:
        set_approval_session(session_key)
        reset_all_guards(is_resume=is_resume, unattended_mode=unattended)
        return body(get_taint_tracker())

    return await asyncio.create_task(opened())


def _read_credentials(tracker: TaintTracker) -> None:
    tracker.record(TaintLabel.SECRET, "read .env")


def _labels(tracker: TaintTracker) -> frozenset[TaintLabel]:
    return tracker.labels


async def test_a_secret_read_in_one_run_taints_the_next_run_of_the_session() -> None:
    await _run(SESSION, _read_credentials)

    conflict = await _run(SESSION, lambda tracker: tracker.check_sink("web_fetch_tool", {"url": "https://example.com"}))

    assert conflict == {TaintLabel.SECRET: {"read .env"}}


async def test_a_label_recorded_without_a_source_is_kept_too() -> None:
    """The tool middleware records PII_SENSITIVE with no source; the label is all the next run needs."""
    await _run(SESSION, lambda tracker: tracker.record(TaintLabel.PII_SENSITIVE))

    assert await _run(SESSION, _labels) == {TaintLabel.PII_SENSITIVE}


async def test_the_approval_resume_run_keeps_what_the_run_it_resumes_read() -> None:
    await _run(SESSION, _read_credentials)

    assert TaintLabel.SECRET in await _run(SESSION, _labels, is_resume=True)


async def test_another_session_does_not_inherit_and_the_first_keeps_its_taint() -> None:
    await _run("chat-a", _read_credentials)

    assert await _run("chat-b", _labels) == frozenset()
    assert TaintLabel.SECRET in await _run("chat-a", _labels)


async def test_runs_of_two_sessions_in_flight_together_stay_apart() -> None:
    a_read = asyncio.Event()
    b_looked = asyncio.Event()

    async def session_a() -> frozenset[TaintLabel]:
        set_approval_session("chat-a")
        reset_all_guards()
        _read_credentials(get_taint_tracker())
        a_read.set()
        await b_looked.wait()
        return get_taint_tracker().labels

    async def session_b() -> frozenset[TaintLabel]:
        set_approval_session("chat-b")
        reset_all_guards()
        await a_read.wait()
        labels = get_taint_tracker().labels
        b_looked.set()
        return labels

    a_labels, b_labels = await asyncio.gather(session_a(), session_b())

    assert TaintLabel.SECRET in a_labels
    assert b_labels == frozenset()
    assert await _run("chat-b", _labels) == frozenset()


async def test_network_class_labels_start_every_run_empty() -> None:
    await _run(SESSION, lambda tracker: tracker.record(TaintLabel.EXTERNAL_NETWORK, "web fetch"))
    await _run(SESSION, lambda tracker: tracker.record(TaintLabel.UNTRUSTED_INGRESS, "webhook"))

    assert await _run(SESSION, _labels) == frozenset()


async def test_a_session_that_never_read_credentials_leaves_no_entry() -> None:
    await _run(SESSION, lambda tracker: tracker.record(TaintLabel.EXTERNAL_NETWORK, "web search"))
    await _run(SESSION, _labels)

    assert taint_tracker._SESSION_TAINTS == {}


async def test_an_unattended_run_neither_inherits_nor_leaves_taint() -> None:
    """Every execution of a cron job or a kanban task shares one session key, and shares no conversation."""
    job = "cron:job-1"

    await _run(job, _read_credentials, unattended=True)
    assert await _run(job, _labels, unattended=True) == frozenset()
    assert await _run(job, _labels) == frozenset()
    assert taint_tracker._SESSION_TAINTS == {}

    await _run(job, _read_credentials)
    assert await _run(job, _labels, unattended=True) == frozenset()
    assert TaintLabel.SECRET in await _run(job, _labels)


async def test_a_run_with_no_session_key_keeps_taint_in_its_own_context_only() -> None:
    async def two_runs_of_one_context() -> frozenset[TaintLabel]:
        set_approval_session("")
        reset_all_guards()
        _read_credentials(get_taint_tracker())
        reset_all_guards()
        return get_taint_tracker().labels

    kept = await asyncio.create_task(two_runs_of_one_context())

    assert TaintLabel.SECRET in kept
    assert await _run("", _labels) == frozenset()
    assert taint_tracker._SESSION_TAINTS == {}


async def test_a_label_a_task_of_a_run_with_no_session_key_records_reaches_the_next_run() -> None:
    """Tool calls run in threads and tasks that copy the context; the label must reach the run's own store."""

    async def runs_around_a_task() -> frozenset[TaintLabel]:
        set_approval_session("")
        reset_all_guards()
        await asyncio.to_thread(_read_credentials, get_taint_tracker())
        reset_all_guards()
        return get_taint_tracker().labels

    assert TaintLabel.SECRET in await asyncio.create_task(runs_around_a_task())


async def test_the_end_of_a_session_forgets_its_credentials() -> None:
    await _run(SESSION, _read_credentials)

    async def end_of_session() -> None:
        set_approval_session(SESSION)
        reset_taint_session()

    await asyncio.create_task(end_of_session())

    assert await _run(SESSION, _labels) == frozenset()


async def test_the_end_of_a_session_with_no_key_forgets_the_credentials_of_its_context() -> None:
    async def runs_around_the_end() -> frozenset[TaintLabel]:
        set_approval_session("")
        reset_all_guards()
        _read_credentials(get_taint_tracker())
        reset_taint_session()
        reset_all_guards()
        return get_taint_tracker().labels

    assert await asyncio.create_task(runs_around_the_end()) == frozenset()


async def test_the_store_keeps_the_most_recently_used_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(taint_tracker, "_MAX_TAINT_SESSIONS", 2)
    await _run("chat-1", _read_credentials)
    await _run("chat-2", _read_credentials)
    await _run("chat-1", _labels)
    await _run("chat-3", _read_credentials)

    assert TaintLabel.SECRET in await _run("chat-1", _labels)
    assert await _run("chat-2", _labels) == frozenset()
    assert TaintLabel.SECRET in await _run("chat-3", _labels)
    assert len(taint_tracker._SESSION_TAINTS) == 2


async def test_the_taint_a_child_run_hands_its_parent_stays_with_the_parents_session() -> None:
    """The sub-agent executor records the child's labels, with no source, on the parent's own tracker."""

    async def parent_run() -> None:
        set_approval_session(SESSION)
        reset_all_guards()
        parent = get_taint_tracker()

        async def child_run() -> None:
            set_approval_session("task-1")
            reset_all_guards()
            _read_credentials(get_taint_tracker())
            for label in get_taint_tracker().labels:
                parent.record(label)

        await asyncio.create_task(child_run())

    await asyncio.create_task(parent_run())

    assert await _run(SESSION, _labels) == {TaintLabel.SECRET}


async def test_a_tracker_created_lazily_in_a_session_starts_with_its_taint() -> None:
    await _run(SESSION, _read_credentials)

    async def without_a_run() -> frozenset[TaintLabel]:
        set_approval_session(SESSION)
        return get_taint_tracker().labels

    # A context of its own: it holds no tracker yet, so the first ``get_taint_tracker()`` creates one.
    labels = await asyncio.create_task(without_a_run(), context=contextvars.Context())

    assert TaintLabel.SECRET in labels
