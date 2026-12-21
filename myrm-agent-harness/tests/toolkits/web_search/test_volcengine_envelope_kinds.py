"""The failure kind the Volcengine adapter declares for each answer, code by code.

The service answers most failures under HTTP 200 with an error envelope: ``CodeN`` is the number of the error, ``Code``
is that number as a string or a name such as ``rate_limit_exceeded``, and ``Message`` is free text. The adapter reads
``CodeN`` first, takes the number of ``Code`` when ``CodeN`` names nothing the table knows, and declares the kind its
table names for that number; a number the table does not name is left to the shared reading of the failure's words. Only the
700901 reply is recorded from the real endpoint, so the other envelopes are built from the documented field shape and
their messages are illustrative.
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from myrm_agent_harness.toolkits.web_search.core.exceptions import SearchAPIError, SearchFailureKind
from myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search import VolcengineDoubaoSearch

from ._fakes import VOLCENGINE_HTTP_CLIENT, answering_http, volcengine_envelope

ACCOUNT = SearchFailureKind.ACCOUNT_STATE
RATE = SearchFailureKind.RATE_LIMITED
TRANSIENT = SearchFailureKind.TRANSIENT


async def _failure_of(response: httpx.Response) -> SearchAPIError:
    with (
        patch(VOLCENGINE_HTTP_CLIENT, return_value=answering_http(response)),
        pytest.raises(SearchAPIError) as raised,
    ):
        await VolcengineDoubaoSearch(api_key="test-key").search("weather", num_results=1)
    return raised.value


@pytest.mark.parametrize(
    ("code", "code_n", "message", "kind"),
    [
        pytest.param("10403", None, "Access denied for this account", ACCOUNT, id="10403"),
        pytest.param("10406", None, "Free quota exhausted", ACCOUNT, id="10406"),
        pytest.param("10408", None, "Package does not support this search type", ACCOUNT, id="10408"),
        pytest.param("10409", None, "Package or key mismatch", ACCOUNT, id="10409"),
        pytest.param("10412", None, "Insufficient points balance", ACCOUNT, id="10412"),
        pytest.param("700429", None, "Too many requests", RATE, id="700429"),
        pytest.param("10500", None, "Internal error", TRANSIENT, id="10500"),
        pytest.param("10501", None, "Service busy", TRANSIENT, id="10501"),
        # The number of the error is CodeN; a Code that is a name carries none.
        pytest.param("rate_limit_exceeded", 700429, "Request rate limit exceeded", RATE, id="codeN_beside_a_name"),
        pytest.param("points_insufficient", 10412, "", ACCOUNT, id="codeN_beside_a_name_and_no_message"),
        pytest.param("10500", 10403, "", ACCOUNT, id="codeN_decides_over_the_number_in_Code"),
        pytest.param("10406", 0, "Free quota exhausted", ACCOUNT, id="a_codeN_the_table_does_not_name_hides_nothing"),
        # The table speaks for the codes it names, whatever the message says.
        pytest.param("10403", None, "request timeout", ACCOUNT, id="declared_kind_beats_a_timeout_word"),
        pytest.param("10500", None, "quota exceeded", TRANSIENT, id="declared_kind_beats_a_quota_word"),
        # A code the table does not name is read from its words like any other failure.
        pytest.param("10407", None, "Concurrency limit reached", None, id="10407_is_not_in_the_documented_codes"),
        pytest.param("99999", None, "quota exhausted", RATE, id="an_unknown_code_with_a_quota_word"),
        pytest.param("99999", None, "something else", None, id="an_unknown_code_without_a_word"),
    ],
)
async def test_an_error_envelope_declares_the_kind_its_code_names(
    code: str, code_n: int | None, message: str, kind: SearchFailureKind | None
) -> None:
    failure = await _failure_of(httpx.Response(200, json=volcengine_envelope(code, message, code_n)))

    assert failure.context.kind is kind
    assert failure.context.retryable is (kind is TRANSIENT)
    assert failure.context.error_code == code


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        pytest.param(401, SearchFailureKind.CONFIG_OR_AUTH, id="401"),
        pytest.param(403, SearchFailureKind.CONFIG_OR_AUTH, id="403"),
        pytest.param(402, ACCOUNT, id="402"),
        pytest.param(429, RATE, id="429"),
        pytest.param(500, TRANSIENT, id="500"),
        pytest.param(400, None, id="400"),
    ],
)
async def test_an_http_failure_has_the_kind_its_status_names(status: int, kind: SearchFailureKind | None) -> None:
    failure = await _failure_of(httpx.Response(status, text="denied"))

    assert failure.context.status_code == status
    assert failure.context.kind is kind
