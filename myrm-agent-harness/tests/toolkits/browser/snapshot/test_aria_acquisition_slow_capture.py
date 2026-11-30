"""The log line of a capture that took long, on a scripted page, with no browser."""

from __future__ import annotations

import logging

import pytest

from myrm_agent_harness.toolkits.browser.exceptions import AriaAcquisitionError
from myrm_agent_harness.toolkits.browser.snapshot import aria_acquisition
from tests.toolkits.browser.snapshot._scripted_page import ScriptedPage, capture_scripted


class TestSlowCapture:
    """The browser returns the text of a page whose iframe stopped answering only at its deadline, and the text does
    not show that an iframe is missing: how long a capture took is the only sign of it."""

    _TEXT = '- button "Go" [ref=e1]'

    @pytest.fixture(autouse=True)
    def short_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(aria_acquisition, "_SLOW_CAPTURE_S", 0.05)

    @staticmethod
    def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
        return [
            record.getMessage()
            for record in caplog.records
            if record.name == aria_acquisition.logger.name and record.levelno == logging.WARNING
        ]

    async def test_a_capture_that_took_long_is_logged_with_its_limit_and_still_returns_its_text(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name):
            capture = await capture_scripted(ScriptedPage(self._TEXT, snapshot_delay_s=0.1))

        assert "e1" in capture.refs
        [message] = self._warnings(caplog)
        assert message.startswith("ARIA capture took ")
        assert "(limit 10s)" in message

    async def test_the_log_names_the_limit_the_caller_set(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name):
            await capture_scripted(ScriptedPage(self._TEXT, snapshot_delay_s=0.1), timeout_ms=3_000)

        [message] = self._warnings(caplog)
        assert "(limit 3s)" in message

    async def test_a_quick_capture_is_not_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name):
            capture = await capture_scripted(ScriptedPage(self._TEXT))

        assert "e1" in capture.refs
        assert self._warnings(caplog) == []

    async def test_a_capture_that_fails_is_reported_as_the_failure_it_is_and_not_as_a_slow_one(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        page = ScriptedPage("", snapshot_error=TimeoutError("Timeout 10000ms exceeded."), snapshot_delay_s=0.1)

        with (
            caplog.at_level(logging.WARNING, logger=aria_acquisition.logger.name),
            pytest.raises(AriaAcquisitionError),
        ):
            await capture_scripted(page)

        assert self._warnings(caplog) == []
