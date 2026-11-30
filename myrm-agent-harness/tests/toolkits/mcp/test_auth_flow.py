"""An HTTP MCP server's credentials are asked of its auth provider as requests go out, not once when the session opens.

``ProviderAuth`` is the ``httpx2`` auth flow both transports carry. These tests run it on a real ``httpx2`` client in
front of a stub server that accepts only the ``Authorization`` values it is given, and check what each request carries,
how often the provider is asked, and what happens to a request the server refuses: it is sent again once, and only when
the provider has something different to send. ``static_headers`` is the other half: which of a config's own headers
stay the same for every request.
"""

from __future__ import annotations

import asyncio
import logging

import httpx2
import pytest

from myrm_agent_harness.toolkits.mcp import auth_flow
from myrm_agent_harness.toolkits.mcp.auth_flow import ProviderAuth, static_headers
from myrm_agent_harness.toolkits.mcp.config import MCPConfig

_URL = "http://srv.test/mcp"
_V1 = {"Authorization": "Bearer v1"}
_V2 = {"Authorization": "Bearer v2"}


class _Provider:
    """Answers each question with the next scripted answer (the last one repeats) and counts the questions."""

    def __init__(self, *answers: dict[str, str] | Exception, delay: float = 0.0) -> None:
        self._answers = list(answers)
        self._delay = delay
        self.questions: list[tuple[str, str]] = []

    @property
    def asked(self) -> int:
        return len(self.questions)

    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        self.questions.append((server_name, server_url))
        if self._delay:
            await asyncio.sleep(self._delay)
        answer = self._answers[min(self.asked, len(self._answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)


class _Server:
    """Accepts the ``Authorization`` values in ``accepted``; answers ``refusal`` to every other request."""

    def __init__(self, *accepted: str, refusal: int = 401) -> None:
        self.accepted = set(accepted)
        self.refusal = refusal
        self.headers: list[dict[str, str]] = []
        self.bodies: list[bytes] = []

    @property
    def presented(self) -> list[str | None]:
        return [headers.get("authorization") for headers in self.headers]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.headers.append(dict(request.headers))
        self.bodies.append(request.content)
        accepted = request.headers.get("authorization") in self.accepted
        return httpx2.Response(200 if accepted else self.refusal, json={})


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _client(provider: _Provider, server: _Server, clock: _Clock | None = None) -> httpx2.AsyncClient:
    flow = ProviderAuth(provider, "srv", _URL, **({"clock": clock} if clock is not None else {}))
    return httpx2.AsyncClient(transport=httpx2.MockTransport(server), auth=flow)


class TestWhatARequestCarries:
    async def test_every_request_carries_the_providers_headers(self) -> None:
        provider, server = _Provider(_V1), _Server("Bearer v1")
        async with _client(provider, server) as client:
            assert (await client.get(_URL)).status_code == 200
            assert (await client.post(_URL, json={"a": 1})).status_code == 200

        assert server.presented == ["Bearer v1", "Bearer v1"]

    async def test_they_replace_a_configured_header_of_the_same_name(self) -> None:
        provider, server = _Provider(_V1), _Server("Bearer v1")
        async with _client(provider, server) as client:
            client.headers["Authorization"] = "Bearer configured"
            await client.get(_URL)

        assert server.presented == ["Bearer v1"]

    async def test_a_header_the_provider_does_not_give_is_not_sent(self) -> None:
        provider, server = _Provider({}), _Server()
        async with _client(provider, server) as client:
            await client.get(_URL)

        assert server.presented == [None]

    async def test_the_provider_is_told_which_server_and_url_it_serves(self) -> None:
        provider = _Provider(_V1)
        async with _client(provider, _Server("Bearer v1")) as client:
            await client.get(_URL)

        assert provider.questions == [("srv", _URL)]


class TestTheCacheWindow:
    async def test_the_provider_is_asked_once_within_the_window(self) -> None:
        provider, server, clock = _Provider(_V1), _Server("Bearer v1"), _Clock()
        async with _client(provider, server, clock) as client:
            await client.get(_URL)
            clock.now += auth_flow._CACHE_TTL_S - 0.1
            await client.get(_URL)

        assert provider.asked == 1

    async def test_a_changed_answer_reaches_the_server_after_the_window(self) -> None:
        provider, server, clock = _Provider(_V1, _V2), _Server("Bearer v1", "Bearer v2"), _Clock()
        async with _client(provider, server, clock) as client:
            await client.get(_URL)
            clock.now += auth_flow._CACHE_TTL_S + 0.1
            await client.get(_URL)

        assert server.presented == ["Bearer v1", "Bearer v2"]

    async def test_concurrent_requests_share_one_question(self) -> None:
        provider, server = _Provider(_V1, delay=0.02), _Server("Bearer v1")
        async with _client(provider, server) as client:
            responses = await asyncio.gather(*(client.get(_URL) for _ in range(8)))

        assert {response.status_code for response in responses} == {200}
        assert provider.asked == 1

    async def test_a_failing_provider_does_not_stop_requests_and_is_logged_once_per_question(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        provider, server = _Provider(RuntimeError("store unavailable")), _Server()
        async with _client(provider, server) as client:
            with caplog.at_level(logging.WARNING, logger=auth_flow.logger.name):
                await client.get(_URL)
                await client.get(_URL)

        assert server.presented == [None, None], "the requests still go out, without the provider's headers"
        assert provider.asked == 2, "one question at the start and one after the first refusal; none for the second"
        warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
        assert len(warnings) == provider.asked
        assert all("'srv'" in record.getMessage() for record in warnings)


class TestARefusedRequest:
    async def test_is_sent_again_once_with_what_the_provider_has_now(self) -> None:
        provider, server = _Provider(_V1, _V2), _Server("Bearer v2")
        async with _client(provider, server) as client:
            response = await client.get(_URL)

        assert response.status_code == 200
        assert server.presented == ["Bearer v1", "Bearer v2"]
        assert provider.asked == 2

    async def test_keeps_its_body_when_sent_again(self) -> None:
        provider, server = _Provider(_V1, _V2), _Server("Bearer v2")
        async with _client(provider, server) as client:
            await client.post(_URL, json={"method": "tools/call"})

        assert server.bodies[0] == server.bodies[1] != b""

    async def test_a_refused_stream_is_sent_again_too(self) -> None:
        provider, server = _Provider(_V1, _V2), _Server("Bearer v2")
        async with _client(provider, server) as client, client.stream("GET", _URL) as response:
            assert response.status_code == 200

        assert server.presented == ["Bearer v1", "Bearer v2"]

    async def test_is_not_sent_again_when_the_provider_has_nothing_new(self) -> None:
        provider, server = _Provider(_V1), _Server()
        async with _client(provider, server) as client:
            response = await client.get(_URL)

        assert response.status_code == 401
        assert server.presented == ["Bearer v1"]
        assert provider.asked == 2, "the provider was asked again, bypassing the window, and had nothing new"

    async def test_a_credential_the_server_keeps_refusing_costs_one_extra_question_per_window(self) -> None:
        provider, server, clock = _Provider(_V1), _Server(), _Clock()
        async with _client(provider, server, clock) as client:
            for _ in range(3):
                await client.get(_URL)
            assert provider.asked == 2

            clock.now += auth_flow._CACHE_TTL_S + 0.1
            await client.get(_URL)

        assert provider.asked == 3, "a new window asks once, and the refusal of the same value is not chased again"
        assert server.presented == ["Bearer v1"] * 4

    async def test_is_returned_when_the_new_credential_is_refused_as_well(self) -> None:
        provider, server = _Provider(_V1, _V2), _Server()
        async with _client(provider, server) as client:
            first = await client.get(_URL)
            second = await client.get(_URL)

        assert first.status_code == second.status_code == 401
        assert server.presented == ["Bearer v1", "Bearer v2", "Bearer v2"]
        assert provider.asked == 2, "the refusal of v2 is not chased: the provider has no other answer to give"

    async def test_concurrent_refusals_are_renewed_by_one_question_and_all_sent_again(self) -> None:
        provider, server = _Provider(_V1, _V2, delay=0.02), _Server("Bearer v1")
        async with _client(provider, server) as client:
            await client.get(_URL)

            server.accepted = {"Bearer v2"}
            responses = await asyncio.gather(*(client.get(_URL) for _ in range(4)))

        assert {response.status_code for response in responses} == {200}
        assert provider.asked == 2, "four refusals of the same credential are answered by one new question"

    async def test_the_headers_the_provider_no_longer_gives_are_dropped_when_sent_again(self) -> None:
        provider = _Provider({**_V1, "X-Key": "k"}, _V2)
        server = _Server("Bearer v2")
        async with _client(provider, server) as client:
            await client.get(_URL)

        assert "x-key" in server.headers[0]
        assert "x-key" not in server.headers[1]

    async def test_an_accepted_request_forgets_the_refusal(self) -> None:
        provider, server = _Provider(_V1), _Server()
        async with _client(provider, server) as client:
            await client.get(_URL)
            assert provider.asked == 2

            server.accepted.add("Bearer v1")
            assert (await client.get(_URL)).status_code == 200

            server.accepted.clear()
            await client.get(_URL)

        assert provider.asked == 3, "the server refused v1 again after accepting it: that is a new refusal"

    @pytest.mark.parametrize("status", [403, 429, 500, 503])
    async def test_only_a_401_is_sent_again(self, status: int) -> None:
        provider, server = _Provider(_V1, _V2), _Server("Bearer v2", refusal=status)
        async with _client(provider, server) as client:
            response = await client.get(_URL)

        assert response.status_code == status
        assert server.presented == ["Bearer v1"]
        assert provider.asked == 1

    async def test_a_transport_failure_is_not_sent_again(self) -> None:
        sent: list[str | None] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            sent.append(request.headers.get("authorization"))
            raise httpx2.ConnectTimeout("no answer", request=request)

        provider = _Provider(_V1, _V2)
        flow = ProviderAuth(provider, "srv", _URL)
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler), auth=flow) as client:
            with pytest.raises(httpx2.ConnectTimeout):
                await client.get(_URL)

        assert sent == ["Bearer v1"]
        assert provider.asked == 1


class TestStaticHeaders:
    @staticmethod
    def _config(**fields: object) -> MCPConfig:
        return MCPConfig(name="srv", description="d", type="streamable_http", url=_URL, **fields)  # type: ignore[arg-type]

    def test_a_server_without_a_provider_keeps_every_configured_header(self) -> None:
        config = self._config(headers={"X-Plain": "p", "X-Ref": "{{secret:KEY}}"})

        assert static_headers(config) == {"X-Plain": "p", "X-Ref": "{{secret:KEY}}"}

    def test_a_secret_reference_is_the_providers_to_supply_not_a_static_header(self) -> None:
        config = self._config(
            headers={"X-Plain": "p", "Authorization": "Bearer {{secret:KEY}}"}, auth_provider=_Provider(_V1)
        )

        assert static_headers(config) == {"X-Plain": "p"}

    def test_a_server_that_has_no_headers_has_none(self) -> None:
        assert static_headers(self._config(auth_provider=_Provider(_V1))) == {}

    def test_a_stdio_server_has_no_http_headers(self) -> None:
        config = MCPConfig(name="srv", description="d", type="stdio", command="x", headers={"X-Plain": "p"})

        assert static_headers(config) == {}
