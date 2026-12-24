"""Classification of failed paid-provider calls: what may be sent again, what may be read again, what is the gateway's."""

from __future__ import annotations

import httpx
import pytest

from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import (
    SubmitOutcome,
    UpstreamRefusedError,
    classify_submit_failure,
    is_gateway_failure,
    is_transient_read_failure,
)


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://provider.example/v1/jobs")
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=httpx.Response(status, request=request))


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("refused"),
        httpx.ConnectTimeout("no connection within the limit"),
        httpx.PoolTimeout("no free connection"),
        _status_error(429),
    ],
    ids=["connect-error", "connect-timeout", "pool-timeout", "rate-limited"],
)
def test_a_failure_that_proves_the_request_never_reached_the_queue_is_not_accepted(exc: Exception) -> None:
    assert classify_submit_failure(exc) is SubmitOutcome.NOT_ACCEPTED


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 409, 422])
def test_a_client_error_refuses_the_request_for_good(status: int) -> None:
    assert classify_submit_failure(_status_error(status)) is SubmitOutcome.REJECTED


def test_a_refusal_inside_a_successful_response_is_a_refusal() -> None:
    assert classify_submit_failure(UpstreamRefusedError("MiniMax video generation failed (1008): balance")) is (
        SubmitOutcome.REJECTED
    )


@pytest.mark.parametrize(
    "exc",
    [
        _status_error(500),
        _status_error(502),
        _status_error(503),
        _status_error(504),
        httpx.ReadTimeout("no answer"),
        httpx.WriteTimeout("upload stalled"),
        httpx.ReadError("connection dropped mid-answer"),
        httpx.RemoteProtocolError("server closed without an answer"),
        RuntimeError("anything unknown"),
        ValueError("malformed answer"),
        TimeoutError(),
    ],
    ids=[
        "http-500",
        "http-502",
        "http-503",
        "http-504",
        "read-timeout",
        "write-timeout",
        "read-error",
        "remote-protocol-error",
        "runtime-error",
        "value-error",
        "builtin-timeout",
    ],
)
def test_a_failure_that_may_follow_acceptance_is_uncertain(exc: Exception) -> None:
    assert classify_submit_failure(exc) is SubmitOutcome.UNCERTAIN


@pytest.mark.parametrize("status", [408, 425, 429, 500, 502, 503, 504])
def test_a_transient_status_may_succeed_when_the_read_is_repeated(status: int) -> None:
    assert is_transient_read_failure(_status_error(status)) is True


@pytest.mark.parametrize("status", [400, 401, 403, 404, 410, 422])
def test_a_status_the_provider_refuses_is_not_repeated(status: int) -> None:
    assert is_transient_read_failure(_status_error(status)) is False


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ReadTimeout("no answer"),
        httpx.ConnectError("refused"),
        httpx.RemoteProtocolError("server closed without an answer"),
        httpx.ReadError("connection dropped"),
    ],
    ids=["read-timeout", "connect-error", "remote-protocol-error", "read-error"],
)
def test_a_transport_failure_may_succeed_when_the_read_is_repeated(exc: Exception) -> None:
    assert is_transient_read_failure(exc) is True


@pytest.mark.parametrize(
    "exc",
    [
        ValueError("malformed answer"),
        RuntimeError("provider says the job failed"),
        UpstreamRefusedError("refusal in the body"),
        TimeoutError(),
    ],
    ids=["value-error", "runtime-error", "refused-in-body", "builtin-timeout"],
)
def test_a_failure_that_is_not_a_transport_problem_is_not_repeated(exc: Exception) -> None:
    assert is_transient_read_failure(exc) is False


def _gateway_answer(status: int) -> httpx.HTTPStatusError:
    """An HTTP error whose text names no status: the status alone has to decide."""
    request = httpx.Request("POST", "https://gateway.example/tool-relay/tts/elevenlabs/voice-1")
    return httpx.HTTPStatusError(
        "the gateway answered", request=request, response=httpx.Response(status, request=request)
    )


class _ProviderError(Exception):
    """An error that carries its status as an attribute, the way the image transport's provider errors do."""

    def __init__(self, status_code: int) -> None:
        super().__init__("provider error")
        self.status_code = status_code


@pytest.mark.parametrize("status", [402, 502, 503, 504])
def test_a_gateway_that_is_down_or_out_of_balance_is_the_gateways_failure(status: int) -> None:
    assert is_gateway_failure(_gateway_answer(status)) is True
    assert is_gateway_failure(_ProviderError(status)) is True


@pytest.mark.parametrize(
    "exc",
    [httpx.ReadTimeout(""), httpx.ConnectTimeout(""), httpx.WriteTimeout(""), httpx.PoolTimeout("")],
    ids=["read-timeout", "connect-timeout", "write-timeout", "pool-timeout"],
)
def test_a_timeout_is_the_gateways_failure_although_it_carries_no_text(exc: Exception) -> None:
    assert str(exc) == ""
    assert is_gateway_failure(exc) is True


@pytest.mark.parametrize("message", ["Insufficient Work Units", "gateway timeout while calling the provider"])
def test_a_failure_whose_words_name_a_missing_credit_or_a_timeout_is_the_gateways_failure(message: str) -> None:
    assert is_gateway_failure(RuntimeError(message)) is True


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500])
def test_an_answer_the_own_key_would_meet_again_is_not_the_gateways_failure(status: int) -> None:
    assert is_gateway_failure(_gateway_answer(status)) is False
    assert is_gateway_failure(_ProviderError(status)) is False


def test_an_unrelated_failure_is_not_the_gateways_failure() -> None:
    assert is_gateway_failure(ValueError("unknown voice")) is False
