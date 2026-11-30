"""Retry rules of the OpenAPI executor.

A 5xx or a dropped connection does not say whether the server already acted, so only GET, HEAD and OPTIONS are
sent again; every other method is sent once.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import httpx
import pytest

from myrm_agent_harness.toolkits.openapi_bridge.config import AuthConfig
from myrm_agent_harness.toolkits.openapi_bridge.http_executor import OpenAPIExecutor

if TYPE_CHECKING:
    from .conftest import Wire

_RETRY_SAFE = ["GET", "HEAD", "OPTIONS"]
_WRITES = ["POST", "PUT", "PATCH", "DELETE"]


def _executor(max_retries: int = 2) -> OpenAPIExecutor:
    return OpenAPIExecutor(
        base_url="https://api.example.com", auth_config=AuthConfig(), timeout=10.0, max_retries=max_retries
    )


class TestRetrySafeMethods:
    @pytest.mark.parametrize("method", _RETRY_SAFE)
    async def test_5xx_is_retried_until_it_succeeds(self, wire: Callable[..., Wire], method: str):
        sent = wire(503, 502, 200)

        result = await _executor().execute(method=method, path="/data")

        assert (result, [request.method for request in sent.sent]) == ("status 200", [method] * 3)

    async def test_5xx_that_never_clears_stops_at_max_retries(self, wire: Callable[..., Wire]):
        sent = wire(500, 500, 500)

        result = await _executor(max_retries=2).execute(method="GET", path="/data")

        assert (result, len(sent.sent)) == ("Error after 3 attempts", 3)

    @pytest.mark.parametrize("failure", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
    async def test_dropped_connection_is_retried(self, wire: Callable[..., Wire], failure: httpx.RequestError):
        sent = wire(failure, 200)

        result = await _executor().execute(method="GET", path="/data")

        assert (result, len(sent.sent)) == ("status 200", 2)

    async def test_lowercase_method_is_still_a_safe_method(self, wire: Callable[..., Wire]):
        sent = wire(503, 200)

        result = await _executor().execute(method="get", path="/data")

        assert (result, [request.method for request in sent.sent]) == ("status 200", ["GET", "GET"])


class TestWriteMethods:
    @pytest.mark.parametrize("method", _WRITES)
    async def test_5xx_is_not_retried(self, wire: Callable[..., Wire], method: str):
        sent = wire(503, 200)

        result = await _executor().execute(method=method, path="/data", body={"k": "v"})

        assert (result, len(sent.sent)) == ("Error after 1 attempt", 1)

    @pytest.mark.parametrize("method", _WRITES)
    @pytest.mark.parametrize("failure", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
    async def test_dropped_connection_is_not_retried(
        self, wire: Callable[..., Wire], method: str, failure: httpx.RequestError
    ):
        sent = wire(failure, 200)

        result = await _executor().execute(method=method, path="/data", body={"k": "v"})

        assert (result, len(sent.sent)) == ("Error after 1 attempt", 1)

    async def test_lowercase_method_is_still_a_write(self, wire: Callable[..., Wire]):
        sent = wire(503, 200)

        await _executor().execute(method="post", path="/data")

        assert len(sent.sent) == 1

    async def test_success_and_client_errors_are_returned_as_they_are(self, wire: Callable[..., Wire]):
        sent = wire(201, 422)
        executor = _executor()

        created = await executor.execute(method="POST", path="/data")
        rejected = await executor.execute(method="POST", path="/data")

        assert (created, rejected, len(sent.sent)) == ("status 201", "Error 422: status 422", 2)
