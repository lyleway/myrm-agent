"""Structured track of the OpenAPI executor: what a script gets back.

A script receives the decoded response, never text clipped for a model, and a failed call is an exception: a value
that comes back is the service's data. The text track shares the dispatch, so its retry and credential rules hold here
too.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import httpx
import pytest

from myrm_agent_harness.core.security.guards.ssrf import SSRFSecurityError
from myrm_agent_harness.core.security.http.secure_fetch import ContentTooLargeError
from myrm_agent_harness.core.security.types import EphemeralUserCredential, with_user_credentials
from myrm_agent_harness.toolkits.openapi_bridge.config import AuthConfig
from myrm_agent_harness.toolkits.openapi_bridge.errors import OpenAPICallError, OpenAPIHttpError
from myrm_agent_harness.toolkits.openapi_bridge.http_executor import OpenAPIExecutor

from .conftest import Reply

if TYPE_CHECKING:
    from .conftest import Wire


def _executor(*, max_retries: int = 2, service_name: str | None = None) -> OpenAPIExecutor:
    return OpenAPIExecutor(
        base_url="https://api.example.com",
        auth_config=AuthConfig(),
        service_name=service_name,
        timeout=10.0,
        max_retries=max_retries,
    )


class TestSuccessIsTheParsedBody:
    async def test_json_is_decoded(self, wire: Callable[..., Wire]):
        wire(Reply(200, '{"id": 7, "tags": ["a", "b"]}'))

        assert await _executor().call("GET", "/pets/7") == {"id": 7, "tags": ["a", "b"]}

    async def test_a_large_response_is_not_clipped(self, wire: Callable[..., Wire]):
        rows = [{"n": n} for n in range(5000)]
        body = "[" + ",".join(f'{{"n": {n}}}' for n in range(5000)) + "]"
        wire(Reply(200, body))

        assert await _executor().call("GET", "/rows") == rows

    async def test_json_without_a_json_content_type_is_still_decoded(self, wire: Callable[..., Wire]):
        wire(Reply(200, '{"ok": true}', content_type="text/plain"))

        assert await _executor().call("GET", "/ping") == {"ok": True}

    async def test_a_body_that_is_not_json_stays_text(self, wire: Callable[..., Wire]):
        wire(Reply(200, "plain words", content_type="text/plain"))

        assert await _executor().call("GET", "/note") == "plain words"

    async def test_invalid_json_with_a_json_content_type_stays_text(self, wire: Callable[..., Wire]):
        wire(Reply(200, "{not json", content_type="application/json"))

        assert await _executor().call("GET", "/broken") == "{not json"

    @pytest.mark.parametrize("reply", [Reply(204), Reply(200, ""), Reply(200, "  \n")])
    async def test_an_empty_body_is_none(self, wire: Callable[..., Wire], reply: Reply):
        wire(reply)

        assert await _executor().call("DELETE", "/pets/7") is None

    async def test_a_json_scalar_is_returned_as_is(self, wire: Callable[..., Wire]):
        wire(Reply(200, "42", content_type="application/json"))

        assert await _executor().call("GET", "/count") == 42


class TestFailureIsAnException:
    @pytest.mark.parametrize("status", [304, 400, 401, 404, 409, 422, 429])
    async def test_a_status_of_300_or_more_raises_with_the_service_answer(self, wire: Callable[..., Wire], status: int):
        wire(Reply(status, '{"error": "refused", "field": "name"}'))

        with pytest.raises(OpenAPIHttpError) as raised:
            await _executor().call("POST", "/pets", body={"name": ""})

        assert (raised.value.status, raised.value.body) == (status, {"error": "refused", "field": "name"})

    async def test_the_message_names_status_reason_and_body(self, wire: Callable[..., Wire]):
        wire(Reply(404, '{"error": "no such pet"}'))

        with pytest.raises(OpenAPIHttpError, match=r'^HTTP 404 Not Found: \{"error":"no such pet"\}$'):
            await _executor().call("GET", "/pets/9")

    async def test_a_text_body_is_part_of_the_message(self, wire: Callable[..., Wire]):
        wire(Reply(403, "forbidden for you", content_type="text/plain"))

        with pytest.raises(OpenAPIHttpError, match=r"^HTTP 403 Forbidden: forbidden for you$"):
            await _executor().call("GET", "/vault")

    async def test_non_ascii_text_is_quoted_as_written(self, wire: Callable[..., Wire]):
        wire(Reply(404, '{"error": "未找到该宠物"}'))

        with pytest.raises(OpenAPIHttpError, match="未找到该宠物"):
            await _executor().call("GET", "/pets/9")

    async def test_an_empty_error_body_leaves_status_and_reason(self, wire: Callable[..., Wire]):
        wire(Reply(502))

        with pytest.raises(OpenAPIHttpError) as raised:
            await _executor().call("POST", "/jobs")

        assert (str(raised.value), raised.value.body) == ("HTTP 502 Bad Gateway", None)

    async def test_a_long_error_body_is_bounded_in_the_message_but_whole_on_the_exception(
        self, wire: Callable[..., Wire]
    ):
        wire(Reply(500, "x" * 50_000, content_type="text/plain"))

        with pytest.raises(OpenAPIHttpError) as raised:
            await _executor().call("POST", "/jobs")

        assert len(str(raised.value)) < 2_200
        assert "50000 chars" in str(raised.value)
        assert raised.value.body == "x" * 50_000

    async def test_both_failures_are_one_exception_family(self):
        assert issubclass(OpenAPIHttpError, OpenAPICallError)


class TestRetryAndTheLastAnswer:
    async def test_a_read_that_keeps_failing_raises_the_last_answer_after_every_attempt(
        self, wire: Callable[..., Wire]
    ):
        sent = wire(Reply(500, '{"try": 1}'), Reply(503, '{"try": 2}'), Reply(502, '{"try": 3}'))

        with pytest.raises(OpenAPIHttpError) as raised:
            await _executor(max_retries=2).call("GET", "/flaky")

        assert (raised.value.status, raised.value.body, len(sent.sent)) == (502, {"try": 3}, 3)

    async def test_a_read_that_recovers_returns_the_good_answer(self, wire: Callable[..., Wire]):
        sent = wire(503, Reply(200, '{"ok": true}'))

        assert await _executor().call("GET", "/flaky") == {"ok": True}
        assert len(sent.sent) == 2

    async def test_a_write_is_sent_once(self, wire: Callable[..., Wire]):
        sent = wire(Reply(503, '{"busy": true}'), Reply(200, "{}"))

        with pytest.raises(OpenAPIHttpError) as raised:
            await _executor().call("POST", "/jobs", body={})

        assert (raised.value.status, len(sent.sent)) == (503, 1)

    async def test_no_answer_after_every_attempt_is_a_call_error(self, wire: Callable[..., Wire]):
        sent = wire(httpx.ConnectError("refused"), httpx.ConnectError("refused"), httpx.ConnectError("refused"))

        with pytest.raises(OpenAPICallError, match=r"^No response after 3 attempts$") as raised:
            await _executor(max_retries=2).call("GET", "/down")

        assert not isinstance(raised.value, OpenAPIHttpError)
        assert len(sent.sent) == 3

    async def test_a_single_send_that_gets_no_answer_says_attempt_not_attempts(self, wire: Callable[..., Wire]):
        wire(httpx.ReadTimeout("slow"))

        with pytest.raises(OpenAPICallError, match=r"^No response after 1 attempt$"):
            await _executor().call("POST", "/jobs", body={})


class TestRefusalsAreCallErrors:
    async def test_a_dot_segment_path_value_is_refused_before_anything_is_sent(self, wire: Callable[..., Wire]):
        sent = wire(Reply(200, "{}"))

        with pytest.raises(OpenAPICallError, match="path parameter 'id' must not be empty or a dot segment"):
            await _executor().call("GET", "/pets/{id}", path_params={"id": ".."})

        assert sent.sent == []

    @pytest.mark.parametrize("path", ["@evil.example/x", ".evil.example/x", "x", ""])
    async def test_a_template_that_would_choose_the_host_is_refused_before_anything_is_sent(
        self, wire: Callable[..., Wire], path: str
    ):
        sent = wire(Reply(200, "{}"))

        with pytest.raises(OpenAPICallError, match="must start with '/'"):
            await _executor().call("GET", path)

        assert sent.sent == []

    async def test_the_ssrf_policy_refusal_is_a_call_error(self, monkeypatch: pytest.MonkeyPatch):
        async def blocked(*_: object, **__: object) -> httpx.Response:
            raise SSRFSecurityError("private address")

        monkeypatch.setattr("myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request", blocked)

        with pytest.raises(OpenAPICallError, match=r"^Blocked by SSRF policy$"):
            await _executor().call("GET", "/internal")

    async def test_an_oversized_response_is_a_call_error(self, monkeypatch: pytest.MonkeyPatch):
        async def too_large(*_: object, **__: object) -> httpx.Response:
            raise ContentTooLargeError("body is 99 MB")

        monkeypatch.setattr("myrm_agent_harness.toolkits.openapi_bridge.http_executor.secure_request", too_large)

        with pytest.raises(OpenAPICallError, match=r"^Response body exceeded the download size limit$"):
            await _executor().call("GET", "/huge")


class TestCredentialRenewalOnTheStructuredTrack:
    @staticmethod
    def _renewing_credential(calls: list[str]) -> EphemeralUserCredential:
        async def renew() -> EphemeralUserCredential | None:
            calls.append("renewed")
            return EphemeralUserCredential(issuer="github", token="fresh", allowed_hosts=frozenset({"api.example.com"}))

        return EphemeralUserCredential(
            issuer="github", token="stale", allowed_hosts=frozenset({"api.example.com"}), refresh_callback=renew
        )

    async def test_a_401_is_answered_by_one_renewal_and_one_resend(self, wire: Callable[..., Wire]):
        sent = wire(Reply(401, '{"error": "expired"}'), Reply(200, '{"login": "octo"}'))
        renewals: list[str] = []

        async with with_user_credentials([self._renewing_credential(renewals)]):
            result = await _executor(service_name="github").call("GET", "/user")

        assert result == {"login": "octo"}
        assert (renewals, [request.headers["Authorization"] for request in sent.sent]) == (
            ["renewed"],
            ["Bearer stale", "Bearer fresh"],
        )

    async def test_a_5xx_to_the_resend_is_raised_and_not_retried(self, wire: Callable[..., Wire]):
        sent = wire(Reply(401, "{}"), Reply(503, '{"busy": true}'), Reply(200, "{}"))

        async with with_user_credentials([self._renewing_credential([])]):
            with pytest.raises(OpenAPIHttpError) as raised:
                await _executor(service_name="github").call("GET", "/user")

        assert (raised.value.status, len(sent.sent)) == (503, 2)
