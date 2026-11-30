"""Fixtures of the OpenAPI bridge tests: a scripted stand-in for the SSRF-guarded HTTP call of the executor."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import httpx
import pytest

_SECURE_REQUEST = "myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request"


@dataclass(frozen=True, slots=True)
class SentRequest:
    """One request exactly as the executor handed it to the HTTP layer (headers copied at send time)."""

    method: str
    url: str
    headers: dict[str, str]


class Wire:
    """Answers every request from a script (a status code, or an exception to raise) and records what was sent."""

    def __init__(self, outcomes: tuple[int | Exception, ...]) -> None:
        self._outcomes = list(outcomes)
        self.sent: list[SentRequest] = []

    async def __call__(
        self, client: httpx.AsyncClient, method: str, url: str, *, headers: dict[str, str], **_: object
    ) -> httpx.Response:
        self.sent.append(SentRequest(method, url, dict(headers)))
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(
            outcome,
            headers={"content-type": "text/plain"},
            text=f"status {outcome}",
            request=httpx.Request(method, url),
        )


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Wire]:
    """Install a scripted wire for the executor: ``wire(401, 502, 200)`` answers three requests in that order."""

    def install(*outcomes: int | Exception) -> Wire:
        scripted = Wire(outcomes)
        monkeypatch.setattr(_SECURE_REQUEST, scripted)
        return scripted

    return install
