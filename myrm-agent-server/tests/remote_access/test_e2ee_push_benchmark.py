"""The E2EE push benchmark runs end to end and what it measures is the real thing, so its published figures cannot rot.

Nothing here judges a speed. What is checked is what a figure rests on: every sealed stream opens to the events that
were sent, no event but a plain one reaches the wire readable, and a sealed event has exactly the size the protocol gives it.
"""

from __future__ import annotations

import math
from typing import cast

import pytest

from tests.benchmarks.bench_e2ee_push import measure
from tests.support.e2ee_browser import E2EEBrowser

_SIZES = (128, 4096)
_EVENTS = 4
_BURST = 12
# ``event: e2ee_frame\ndata: {"v":2,"c":"<frame>"}\n\n`` around the base64url frame.
_ENVELOPE_BYTES = len('event: e2ee_frame\ndata: {"v":2,"c":""}\n\n')
# A frame is the 8-byte counter, the ciphertext, and the 16-byte Poly1305 tag.
_FRAME_OVERHEAD_BYTES = 8 + 16


async def _report() -> dict[str, object]:
    return await measure(events=_EVENTS, interval_ms=1.0, burst=_BURST, sizes=_SIZES)


def _sizes(report: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], report["sizes"])


@pytest.mark.asyncio
async def test_each_size_reports_both_modes_with_the_samples_that_were_taken() -> None:
    report = await _report()

    assert [entry["event_bytes"] for entry in _sizes(report)] == list(_SIZES)
    for entry in _sizes(report):
        latency = cast(dict[str, dict[str, float]], entry["push_latency_ms"])
        assert {mode: summary["n"] for mode, summary in latency.items()} == {"plain": _EVENTS, "e2ee": _EVENTS}
        for summary in latency.values():
            assert 0 <= summary["median_ms"] <= summary["p95_ms"] <= summary["max_ms"]


@pytest.mark.asyncio
async def test_only_the_plain_mode_puts_events_on_the_wire_in_the_clear() -> None:
    report = await _report()

    assert report["plaintext_events_on_the_wire"] == {"plain": len(_SIZES) * (_EVENTS + _BURST), "e2ee": 0}


@pytest.mark.asyncio
async def test_a_sealed_event_is_the_envelope_around_its_frame_and_a_plain_one_is_itself() -> None:
    report = await _report()

    for entry in _sizes(report):
        size = cast(int, entry["event_bytes"])
        wire = cast(dict[str, float], entry["wire_bytes_per_event"])
        assert wire["plain"] == size
        assert wire["e2ee"] == _ENVELOPE_BYTES + math.ceil(4 * (size + _FRAME_OVERHEAD_BYTES) / 3)


@pytest.mark.asyncio
async def test_a_stream_that_does_not_open_to_the_events_sent_is_not_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(E2EEBrowser, "open_events", lambda *_args: ["data: something else\n\n"])

    with pytest.raises(RuntimeError, match="does not open to the events that were sent"):
        await _report()
