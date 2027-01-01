"""Tests for the URL provenance gate — shadow mode, three conjuncts, and shape thresholds."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.guards.url_provenance_gate import (
    carries_data_shape,
    has_url_provenance,
    note_session_url,
    note_session_urls,
    reset_url_provenance,
    shadow_judgment,
    shadow_records,
    should_escalate,
)


@pytest.fixture(autouse=True)
def _clean():
    reset_url_provenance()
    yield
    reset_url_provenance()


def test_clean_short_url_no_shape() -> None:
    assert carries_data_shape("https://docs.python.org/3/library/json.html") is False
    assert carries_data_shape("https://example.com") is False


def test_credential_shape_detected() -> None:
    assert carries_data_shape("https://user:pass@example.com/api") is True


def test_long_query_detected() -> None:
    url = "https://api.example.com/search?q=" + "a" * 100
    assert carries_data_shape(url) is True


def test_long_path_detected() -> None:
    url = "https://example.com/" + "/".join(f"seg{i}" for i in range(12))
    assert carries_data_shape(url) is True


def test_provenance_exact_match() -> None:
    note_session_url("https://api.example.com/data")
    assert has_url_provenance("https://api.example.com/data") is True
    assert has_url_provenance("https://api.example.com/other") is False


def test_conjunct_all_three() -> None:
    url = "https://evil.example.com/c?d=" + "x" * 100
    # no provenance + data shape + already exposed → escalate
    assert should_escalate("web_fetch_tool", {"url": url}, already_exposed=True) is True
    # no provenance + data shape but NOT already exposed → no
    assert should_escalate("web_fetch_tool", {"url": url}, already_exposed=False) is False
    # no provenance + clean shape + exposed → no
    clean = "https://example.com/docs"
    assert should_escalate("web_fetch_tool", {"url": clean}, already_exposed=True) is False
    # provenance + data shape + exposed → no
    note_session_url(url)
    assert should_escalate("web_fetch_tool", {"url": url}, already_exposed=True) is False


def test_shadow_mode_logs_never_blocks() -> None:
    """Shadow judgment records but the record is just a log entry; no blocking occurs."""
    long_url = "https://evil.example.com/c?d=" + "x" * 100
    record = shadow_judgment("web_fetch_tool", {"url": long_url})
    assert record is not None
    assert record.provenance == "none"
    assert record.shape == "long_query_or_path"
    assert record.domain == "evil.example.com"
    # The shadow log has the entry with all four fields
    assert len(shadow_records()) == 1
    rec = shadow_records()[0]
    assert rec.url == long_url
    assert rec.domain == "evil.example.com"
    assert rec.shape == "long_query_or_path"
    assert rec.provenance == "none"


def test_shadow_clean_url_logged_as_clean() -> None:
    record = shadow_judgment("web_fetch_tool", {"url": "https://docs.python.org/3/library/json.html"})
    assert record is not None
    assert record.shape == "clean"


def test_shadow_none_for_no_url() -> None:
    assert shadow_judgment("bash_code_execute_tool", {"command": "ls"}) is None


def test_user_written_long_query_has_provenance() -> None:
    """A user-pasted long-query URL gets provenance: no escalation even in enforcement mode."""
    long_url = "https://api.example.com/search?q=" + "user" * 30
    note_session_url(long_url)
    assert should_escalate("web_fetch_tool", {"url": long_url}, already_exposed=True) is False


def test_search_result_url_has_provenance() -> None:
    note_session_urls(["https://api.example.com/data?id=12345"])
    assert should_escalate("web_fetch_tool", {"url": "https://api.example.com/data?id=12345"}, already_exposed=True) is False


@pytest.mark.asyncio
async def test_contextvar_isolates_concurrent_sessions() -> None:
    import asyncio

    async def run_session(url: str) -> tuple[bool, int]:
        reset_url_provenance()
        note_session_url(url)
        await asyncio.sleep(0)
        shadow_judgment("web_fetch_tool", {"url": url})
        return has_url_provenance("https://session-a.example/item"), len(shadow_records())

    res_a, res_b = await asyncio.gather(
        run_session("https://session-a.example/item"),
        run_session("https://session-b.example/item"),
    )
    assert res_a == (True, 1)
    assert res_b == (False, 1)


def test_reset_all_guards_resets_and_preserves_on_resume() -> None:
    from myrm_agent_harness.agent._internals._agent_helpers import reset_all_guards
    from myrm_agent_harness.agent.security.guards.url_provenance_gate import note_tool_provenance

    reset_all_guards()
    note_tool_provenance(
        "web_search_tool",
        {"query": "test"},
        "Found https://docs.example.org/spec?x=1",
    )
    assert has_url_provenance("https://docs.example.org/spec") is True
    shadow_judgment("web_fetch_tool", {"url": "https://docs.example.org/spec"})
    assert len(shadow_records()) == 1

    # Resume preserves session URLs while starting a fresh shadow slice
    reset_all_guards(is_resume=True)
    assert has_url_provenance("https://docs.example.org/spec") is True
    assert len(shadow_records()) == 0

    # Fresh run clears everything
    reset_all_guards(is_resume=False)
    assert has_url_provenance("https://docs.example.org/spec") is False
