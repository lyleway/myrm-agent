"""The verdict each kind of provider failure gets, input by input.

One table answers, for every failure a provider can answer with, the three questions the engine acts on: how often the
retry loop asks the provider again, what the chain does to its credential (nothing, the short rate-limit cooldown, or the
long depleted one) and whether the failure ends in the hands of whoever owns the search configuration. Each row runs the
production retry loop and the production chain; only the provider's reply is faked.

A change in how failures are read may move a row only by editing that row, with the reason beside it: the table is
the baseline the readings are compared against. The Volcengine envelopes have their own table.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from myrm_agent_harness.toolkits.web_search.core.exceptions import SearchConfigError
from myrm_agent_harness.toolkits.web_search.providers.chain import ProviderQuotaStatus
from myrm_agent_harness.toolkits.web_search.providers.rest_search import SearchHTTPError

from ._fakes import FakeAPIConnectionError, HopVerdict, raising_hop_verdict

HEALTHY = ProviderQuotaStatus.HEALTHY
RATE_LIMITED = ProviderQuotaStatus.RATE_LIMITED
DEPLETED = ProviderQuotaStatus.DEPLETED

_PLAN_LIMIT_BODY = '{"detail":{"error":"This request exceeds your plan\'s set usage limit."}}'
_BRAVE_PER_SECOND_LIMIT = json.dumps(
    {
        "type": "ErrorResponse",
        "error": {
            "status": 429,
            "detail": "Request rate limit exceeded for plan",
            "meta": {"plan": "Free", "rate_limit": 1, "rate_current": 1, "quota_limit": 2000, "quota_current": 342},
            "code": "RATE_LIMITED",
        },
    }
)
_EXA_NO_MORE_CREDITS = '{"requestId": "r", "error": "The account has no remaining credits.", "tag": "NO_MORE_CREDITS"}'

_ROWS: list[tuple[str, Callable[[], Exception], HopVerdict]] = [
    # The provider is down: ask again, never touch the credential.
    ("http_408", lambda: SearchHTTPError("tavily", 408, ""), HopVerdict(3, HEALTHY)),
    ("http_500", lambda: SearchHTTPError("tavily", 500, "<html>Internal Server Error</html>"), HopVerdict(3, HEALTHY)),
    ("http_502_page", lambda: SearchHTTPError("tavily", 502, "<html>Bad gateway</html>"), HopVerdict(3, HEALTHY)),
    ("http_503", lambda: SearchHTTPError("tavily", 503, ""), HopVerdict(3, HEALTHY)),
    ("http_504", lambda: SearchHTTPError("tavily", 504, ""), HopVerdict(3, HEALTHY)),
    ("timeout_with_message", lambda: TimeoutError("tavily search request timed out"), HopVerdict(3, HEALTHY)),
    ("timeout_without_message", lambda: TimeoutError(), HopVerdict(3, HEALTHY)),
    (
        "connection_error",
        lambda: ConnectionError("tavily search connection failed: ConnectError: boom"),
        HopVerdict(3, HEALTHY),
    ),
    ("dns_failure", lambda: OSError("nodename nor servname provided, or not known"), HopVerdict(3, HEALTHY)),
    # The request or the answer is at fault: one attempt, no cooldown.
    ("http_400", lambda: SearchHTTPError("tavily", 400, ""), HopVerdict(1, HEALTHY)),
    (
        "http_400_validation",
        lambda: SearchHTTPError("tavily", 400, "Invalid request: missing field 'query'"),
        HopVerdict(1, HEALTHY),
    ),
    ("http_404", lambda: SearchHTTPError("tavily", 404, "Not Found"), HopVerdict(1, HEALTHY)),
    (
        "http_422_validation",
        lambda: SearchHTTPError("tavily", 422, '{"detail": "Unable to validate request parameter(s)."}'),
        HopVerdict(1, HEALTHY),
    ),
    (
        "non_json_answer",
        lambda: ValueError("tavily search answered with a non-JSON body: '<html>oops</html>'"),
        HopVerdict(1, HEALTHY),
    ),
    ("plain_runtime_error", lambda: RuntimeError("unexpected search failure"), HopVerdict(1, HEALTHY)),
    # The credential is turned away: the configuration's owner has to act, and no cooldown helps.
    (
        "http_401_rejected_key",
        lambda: SearchHTTPError("tavily", 401, '{"detail": {"error": "Unauthorized: missing or invalid API key."}}'),
        HopVerdict(1, HEALTHY, terminal=True),
    ),
    (
        "http_403_denied",
        lambda: SearchHTTPError("serper", 403, '{"message": "Unauthorized.", "statusCode": 403}'),
        HopVerdict(1, HEALTHY, terminal=True),
    ),
    (
        "missing_key",
        lambda: SearchConfigError("search requires API key configuration", config_key="api_key"),
        HopVerdict(1, HEALTHY, terminal=True),
    ),
    (
        "key_the_adapter_recognised_as_refused",
        lambda: SearchConfigError.key_rejected("brave"),
        HopVerdict(1, HEALTHY, terminal=True),
    ),
    ("gateway_500_wrapping_invalid_key", lambda: FakeAPIConnectionError("Invalid API key"), HopVerdict(1, HEALTHY)),
    # The provider says to slow down: the short cooldown. The Brave row is pinned by test_chain_payment_required.py:
    # its body names the monthly quota yet must never bench the credential for the long window.
    ("http_429", lambda: SearchHTTPError("tavily", 429, "Too Many Requests"), HopVerdict(1, RATE_LIMITED)),
    (
        "http_429_brave_per_second",
        lambda: SearchHTTPError("brave", 429, _BRAVE_PER_SECOND_LIMIT),
        HopVerdict(1, RATE_LIMITED),
    ),
    # A request id in the page that happens to read 429 counts as a rate limit: the markers are substring matches.
    (
        "http_502_page_with_a_request_id_reading_429",
        lambda: SearchHTTPError("tavily", 502, "<html>Bad gateway cf-ray: 8a1c429d7e5f6a01</html>"),
        HopVerdict(1, RATE_LIMITED),
    ),
    # The account has nothing left to give: the long cooldown.
    ("http_402_empty_body", lambda: SearchHTTPError("tavily", 402, "{}"), HopVerdict(1, DEPLETED)),
    (
        "http_402_no_more_credits",
        lambda: SearchHTTPError("exa_ai", 402, _EXA_NO_MORE_CREDITS),
        HopVerdict(1, DEPLETED),
    ),
    ("http_432_plan_limit", lambda: SearchHTTPError("tavily", 432, _PLAN_LIMIT_BODY), HopVerdict(1, DEPLETED)),
    ("http_500_plan_limit", lambda: SearchHTTPError("tavily", 500, _PLAN_LIMIT_BODY), HopVerdict(1, DEPLETED)),
    (
        "gateway_500_wrapping_plan_limit",
        lambda: FakeAPIConnectionError(f"TavilyException - {_PLAN_LIMIT_BODY}"),
        HopVerdict(1, DEPLETED),
    ),
    # Failures with no status, whose words alone say what happened. A quota word is also what a provider writes for a
    # per-second limit, so without a status it earns the short cooldown; a provider that means the account's own state
    # says so with a status or a code its adapter declares.
    (
        "statusless_quota_exhausted",
        lambda: Exception("API Error [10406]: quota exhausted"),
        HopVerdict(1, RATE_LIMITED),
    ),
    (
        "statusless_monthly_usage_limit",
        lambda: Exception("Monthly usage limit reached: quota_exceeded"),
        HopVerdict(1, RATE_LIMITED),
    ),
]


@pytest.mark.parametrize(
    ("make_error", "expected"),
    [pytest.param(make_error, expected, id=name) for name, make_error, expected in _ROWS],
)
async def test_a_failing_provider_gets_the_verdict_its_row_records(
    make_error: Callable[[], Exception], expected: HopVerdict
) -> None:
    assert await raising_hop_verdict(make_error()) == expected
