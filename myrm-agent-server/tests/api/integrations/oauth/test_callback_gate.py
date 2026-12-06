"""What a redirect means to an OAuth callback: the state decides first, one redirect reaches the exchange, a repeat waits."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.responses import HTMLResponse

from app.api.integrations.oauth import callback_gate
from app.api.integrations.oauth.callback_gate import EXCHANGING, Pending, admit_callback
from app.api.integrations.oauth.result_page import OAuthOutcome, oauth_result_response

_EXPIRY_SECONDS = 600


def _record(age_seconds: float = 0.0) -> Pending:
    return {"created_at": str(time.time() - age_seconds)}


def _fresh_attempt() -> tuple[dict[str, Pending], dict[str, float]]:
    return {"s": _record()}, {}


async def _admit(
    pending: dict[str, Pending],
    completed: dict[str, float],
    *,
    state: str = "s",
    code: str = "c",
    error: str | None = None,
    description: str | None = None,
) -> HTMLResponse | Pending:
    return await admit_callback(
        integration="Test",
        state=state,
        code=code,
        error=error,
        error_description=description,
        pending_table=pending,
        completed_table=completed,
        expiry_seconds=_EXPIRY_SECONDS,
    )


def _is_page(result: HTMLResponse | Pending, outcome: OAuthOutcome, detail: str | None = None) -> bool:
    return isinstance(result, HTMLResponse) and result.body == oauth_result_response(outcome, detail=detail).body


@pytest.fixture(autouse=True)
def _quick_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(callback_gate, "_WAIT_POLL_SECONDS", 0.01)


@pytest.mark.parametrize("state", ["", "unknown"])
async def test_a_redirect_without_a_known_state_is_expired_whatever_else_it_carries(state: str) -> None:
    for error, description in ((None, None), ("access_denied", "words from the query")):
        result = await _admit({}, {}, state=state, error=error, description=description)
        assert _is_page(result, OAuthOutcome.EXPIRED)


async def test_a_finished_attempt_answers_success_again() -> None:
    assert _is_page(await _admit({}, {"s": time.time()}, error="access_denied"), OAuthOutcome.SUCCESS)


async def test_a_provider_error_ends_the_attempt_and_shows_its_description() -> None:
    pending = {"s": _record()}
    result = await _admit(pending, {}, code="", error="access_denied", description="No thanks")
    assert _is_page(result, OAuthOutcome.DENIED, detail="No thanks")
    assert "s" not in pending


async def test_a_provider_error_code_goes_to_the_log_not_the_page(caplog: pytest.LogCaptureFixture) -> None:
    result = await _admit({"s": _record()}, {}, code="", error="access_denied")
    assert _is_page(result, OAuthOutcome.DENIED)
    assert "access_denied" in caplog.text


async def test_a_provider_error_code_is_logged_cut_short_and_on_one_line(caplog: pytest.LogCaptureFixture) -> None:
    """The code comes from the query string, so a sender could use it to flood the log or to forge a line in it."""
    prefix = "denied\nforged line: "
    await _admit({"s": _record()}, {}, code="", error=prefix + "x" * 1000)
    message = caplog.records[-1].getMessage()
    assert "\n" not in message
    assert "x" * (200 - len(prefix)) in message
    assert "x" * (200 - len(prefix) + 1) not in message


async def test_a_redirect_with_neither_code_nor_error_fails_and_releases_the_attempt(caplog: pytest.LogCaptureFixture) -> None:
    pending = {"s": _record()}
    assert _is_page(await _admit(pending, {}, code=""), OAuthOutcome.FAILED)
    assert "s" not in pending
    assert "neither a code nor an error" in caplog.text


async def test_an_attempt_older_than_its_lifetime_is_expired_and_dropped() -> None:
    pending = {"s": _record(age_seconds=_EXPIRY_SECONDS + 1)}
    assert _is_page(await _admit(pending, {}), OAuthOutcome.EXPIRED)
    assert "s" not in pending


async def test_an_attempt_past_its_lifetime_is_expired_even_when_the_provider_reports_an_error() -> None:
    pending = {"s": _record(age_seconds=_EXPIRY_SECONDS + 1)}
    result = await _admit(pending, {}, code="", error="access_denied", description="No thanks")
    assert _is_page(result, OAuthOutcome.EXPIRED)
    assert "s" not in pending


async def test_the_first_redirect_is_admitted_and_the_attempt_stays_pending() -> None:
    pending = {"s": _record()}
    record = pending["s"]
    assert await _admit(pending, {}, code="abc") is record
    assert pending["s"] is record
    assert EXCHANGING in record


async def _repeat_while_exchanging(
    pending: dict[str, Pending], completed: dict[str, float], *, age_seconds: float = 0.0
) -> asyncio.Task[HTMLResponse | Pending]:
    assert not isinstance(await _admit(pending, completed), HTMLResponse)
    pending["s"]["created_at"] = str(time.time() - age_seconds)
    repeat = asyncio.create_task(_admit(pending, completed))
    await asyncio.sleep(0.05)
    assert not repeat.done()
    assert "s" in pending
    return repeat


@pytest.mark.parametrize("age_seconds", [0.0, _EXPIRY_SECONDS + 1], ids=["fresh", "past-its-lifetime"])
async def test_a_repeat_waits_for_the_exchange_and_shows_its_success(age_seconds: float) -> None:
    pending, completed = _fresh_attempt()
    repeat = await _repeat_while_exchanging(pending, completed, age_seconds=age_seconds)
    completed["s"] = time.time()
    del pending["s"]
    assert _is_page(await repeat, OAuthOutcome.SUCCESS)


async def test_a_repeat_shows_expired_when_the_exchange_failed() -> None:
    pending, completed = _fresh_attempt()
    repeat = await _repeat_while_exchanging(pending, completed)
    del pending["s"]
    assert _is_page(await repeat, OAuthOutcome.EXPIRED)


async def test_a_repeat_stops_waiting_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(callback_gate, "_WAIT_LIMIT_SECONDS", 0.1)
    pending = {"s": _record()}
    assert not isinstance(await _admit(pending, {}), HTMLResponse)
    repeat = await asyncio.wait_for(_admit(pending, {}), timeout=5)
    assert _is_page(repeat, OAuthOutcome.EXPIRED)


async def test_a_repeat_waits_thirty_seconds_for_an_exchange_that_never_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit is read off a clock that advances by the sleeps it is asked for, so the real thirty seconds cost nothing."""
    elapsed = 0.0

    async def advance(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    monkeypatch.setattr(callback_gate, "asyncio", SimpleNamespace(sleep=advance))
    monkeypatch.setattr(callback_gate, "time", SimpleNamespace(monotonic=lambda: elapsed, time=time.time))
    pending = {"s": _record()}
    assert not isinstance(await _admit(pending, {}), HTMLResponse)

    assert _is_page(await _admit(pending, {}), OAuthOutcome.EXPIRED)
    assert 30.0 <= elapsed < 31.0


async def test_only_one_of_many_concurrent_redirects_is_admitted() -> None:
    pending, completed = _fresh_attempt()
    redirects = [asyncio.create_task(_admit(pending, completed)) for _ in range(20)]
    await asyncio.sleep(0.05)
    completed["s"] = time.time()
    del pending["s"]
    results = await asyncio.gather(*redirects)
    assert sum(not isinstance(result, HTMLResponse) for result in results) == 1
    assert all(_is_page(result, OAuthOutcome.SUCCESS) for result in results if isinstance(result, HTMLResponse))
