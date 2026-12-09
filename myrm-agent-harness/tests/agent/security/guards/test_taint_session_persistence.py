"""Tests for R7: credential-class taint persistence across runs (the session contract)."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.guards.taint_tracker import (
    TaintLabel,
    get_taint_tracker,
    reset_taint_session,
    reset_taint_tracker,
)


@pytest.fixture(autouse=True)
def _clean():
    reset_taint_session()
    yield
    reset_taint_session()


def test_secret_survives_run_boundary() -> None:
    """Round 1: read a secret. Round 2 (a new run): the taint is still there."""
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.SECRET, "read .env")
    assert TaintLabel.SECRET in tracker._taints
    reset_taint_tracker()  # what reset_all_guards does at the start of every run
    tracker2 = get_taint_tracker()
    assert TaintLabel.SECRET in tracker2._taints
    assert "read .env" in tracker2._taints[TaintLabel.SECRET]


def test_pii_sensitive_survives_run_boundary() -> None:
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.PII_SENSITIVE, "read user profile")
    reset_taint_tracker()
    tracker2 = get_taint_tracker()
    assert TaintLabel.PII_SENSITIVE in tracker2._taints


def test_external_network_does_not_persist() -> None:
    """Network-class labels stay per-run: they are near-constant after one web use."""
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.EXTERNAL_NETWORK, "web fetch")
    reset_taint_tracker()
    tracker2 = get_taint_tracker()
    assert TaintLabel.EXTERNAL_NETWORK not in tracker2._taints


def test_approval_resume_also_preserves() -> None:
    """reset_all_guards(is_resume=True) goes through the same reset_taint_tracker path."""
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.SECRET, "read .env")
    # Simulate what reset_all_guards(is_resume=True) does for the taint tracker
    reset_taint_tracker()
    tracker2 = get_taint_tracker()
    assert TaintLabel.SECRET in tracker2._taints
    tracker2.record(TaintLabel.SECRET, "read another .env")
    reset_taint_tracker()  # second boundary
    tracker3 = get_taint_tracker()
    assert TaintLabel.SECRET in tracker3._taints
    assert "read .env" in tracker3._taints[TaintLabel.SECRET]
    assert "read another .env" in tracker3._taints[TaintLabel.SECRET]


def test_new_session_does_not_inherit() -> None:
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.SECRET, "read .env")
    reset_taint_session()  # the session truly ends
    tracker2 = get_taint_tracker()
    assert TaintLabel.SECRET not in tracker2._taints


def test_clean_session_stays_clean_across_boundaries() -> None:
    """A session that never read credentials: crossing a run boundary adds nothing."""
    tracker = get_taint_tracker()
    tracker.record(TaintLabel.EXTERNAL_NETWORK, "web search")
    reset_taint_tracker()
    tracker2 = get_taint_tracker()
    # No SECRET, no PII_SENSITIVE; EXTERNAL_NETWORK was also cleared (per-run)
    assert not tracker2._taints