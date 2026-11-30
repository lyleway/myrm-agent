"""The log line of a capture that took long, on a scripted page, with no browser."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError
from myrm_agent_harness.toolkits.browser.snapshot import aria_acquisition
from tests.toolkits.browser.snapshot._scripted_page import ScriptedPage, capture_scripted

_TEXT = '- button "Go" [ref=e1]'


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == aria_acquisition.logger.name and record.levelno == logging.WARNING
    ]


class TestSlowCapture:
    """The browser returns the text of a page whose iframe stopped answering only at its deadline, and the text does
    not show that an iframe is missing: how long a capture took is the only sign of it."""

    @pytest.fixture(autouse=True)
    def short_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(aria_acquisition, "_SLOW_CAPTURE_S", 0.05)

    async def test_a_capture_that_took_long_is_logged_with_its_limit_and_still_returns_its_text(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name):
            capture = await capture_scripted(ScriptedPage(_TEXT, snapshot_delay_s=0.1))

        assert "e1" in capture.refs
        [message] = _warnings(caplog)
        assert message.startswith("ARIA capture took ")
        assert "(limit 10s)" in message

    async def test_the_log_names_the_limit_the_caller_set(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name):
            await capture_scripted(ScriptedPage(_TEXT, snapshot_delay_s=0.1), timeout_ms=3_000)

        [message] = _warnings(caplog)
        assert "(limit 3s)" in message

    async def test_a_quick_capture_is_not_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name):
            capture = await capture_scripted(ScriptedPage(_TEXT))

        assert "e1" in capture.refs
        assert _warnings(caplog) == []

    async def test_a_capture_that_fails_is_reported_as_the_failure_it_is_and_not_as_a_slow_one(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        page = ScriptedPage("", snapshot_error=TimeoutError("Timeout 10000ms exceeded."), snapshot_delay_s=0.1)

        with (
            caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name),
            pytest.raises(AriaAcquisitionError),
        ):
            await capture_scripted(page)

        assert _warnings(caplog) == []


class TestSlowCaptureThreshold:
    """A capture that runs to the default 10 s deadline is the one the log exists for, so the threshold sits below the
    deadline; the production value is used here, on a clock that reads the elapsed time instead of waiting for it."""

    @pytest.mark.parametrize(
        ("elapsed_s", "logged"),
        [(4.99, False), (5.0, True), (10.0, True)],
        ids=["just under 5 s", "5 s", "the default deadline"],
    )
    async def test_a_capture_is_logged_from_five_seconds_on(
        self, elapsed_s: float, logged: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Read when the browser call starts and when it returns; only `_native_text` reads the clock.
        clock = iter([0.0, elapsed_s])
        monkeypatch.setattr(aria_acquisition, "time", SimpleNamespace(monotonic=lambda: next(clock)))

        with caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name):
            await capture_scripted(ScriptedPage(_TEXT))

        assert bool(_warnings(caplog)) is logged
