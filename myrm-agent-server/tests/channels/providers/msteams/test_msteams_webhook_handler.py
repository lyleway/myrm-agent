"""The HTTP route ``MSTeamsChannel.register_routes`` binds answers every activity with a status and a body.

The route is driven end to end: a real Starlette request, adapted exactly as the FastAPI registrar does, goes through
the real security middleware and the registered handler; only the sign-in check and the activity processing are replaced.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from app.channels.implementations.fastapi.adapters import FastAPIRequestAdapter
from app.channels.protocols.route_registrar import GenericRequest, GenericResponse
from app.channels.providers.msteams import MSTeamsChannel
from app.channels.testing.route_testing import MockRouteRegistrar


def _request(body: bytes) -> GenericRequest:
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/webhook",
        "query_string": b"",
        "headers": headers,
        "client": ("203.0.113.7", 40000),
    }
    return FastAPIRequestAdapter().adapt(Request(scope, receive))


def _bound(*, signed_in: bool = True) -> tuple[AsyncMock, MockRouteRegistrar]:
    channel = MSTeamsChannel(app_id="test_app_id", app_password="test_app_password")
    channel._jwt_verifier.verify = AsyncMock(return_value=signed_in)  # type: ignore[method-assign]
    process = AsyncMock()
    channel.handle_activity = process  # type: ignore[method-assign]
    registrar = MockRouteRegistrar()
    channel.register_routes(registrar)
    return process, registrar


async def _post(registrar: MockRouteRegistrar, body: bytes) -> GenericResponse:
    return await registrar.registered_routes[0].handler(_request(body))


@pytest.mark.asyncio
async def test_an_activity_is_processed_and_acknowledged_with_an_empty_body() -> None:
    process, registrar = _bound()
    activity = {"type": "message", "text": "hello"}

    response = await _post(registrar, json.dumps(activity).encode())

    assert (response.status_code, response.headers, response.body) == (200, {}, b"")
    process.assert_awaited_once_with(activity)


@pytest.mark.asyncio
async def test_an_activity_that_fails_the_sign_in_check_is_refused_without_processing() -> None:
    process, registrar = _bound(signed_in=False)

    response = await _post(registrar, b'{"type": "message"}')

    assert response.status_code == 403
    assert json.loads(response.body)["type"].endswith("/signature-invalid")
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_body_that_is_not_json_is_not_processed() -> None:
    process, registrar = _bound()

    response = await _post(registrar, b"not json")

    assert (response.status_code, response.headers, response.body) == (400, {}, b"Invalid JSON")
    process.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failure_while_processing_answers_500_without_the_reason() -> None:
    process, registrar = _bound()
    process.side_effect = RuntimeError("secret internal detail")

    response = await _post(registrar, b'{"type": "message"}')

    assert (response.status_code, response.headers, response.body) == (500, {}, b"Internal error")
