"""The verdict each Volcengine error envelope gets, code by code.

The service answers most failures under HTTP 200 with an envelope ``ResponseMetadata.Error`` holding ``CodeN`` (a number),
``Code`` (a string) and ``Message``. The envelopes below are built by hand from that field shape; the 700901 reply is
the one recorded from the real endpoint, and no other real reply was available, so the messages are illustrative and
only the codes carry meaning. The rows run the production adapter, retry loop and chain with a faked HTTP answer and
say how often the retry loop asked, what the chain did to the credential and whether the failure is the configuration
owner's to fix. A code the adapter's table names gets the kind the table declares, whatever the message says; a code
outside the table is read from its words like any other failure.
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from myrm_agent_harness.toolkits.web_search.providers.chain import ProviderQuotaStatus

from ._fakes import VOLCENGINE_HTTP_CLIENT, HopVerdict, answering_http, failing_hop_config, hop_verdict
from ._fakes import volcengine_envelope as envelope

HEALTHY = ProviderQuotaStatus.HEALTHY
RATE_LIMITED = ProviderQuotaStatus.RATE_LIMITED
DEPLETED = ProviderQuotaStatus.DEPLETED


async def envelope_verdict(body: dict[str, object]) -> HopVerdict:
    """The verdict on a Volcengine provider whose every attempt is answered with ``body``."""
    http = answering_http(httpx.Response(200, json=body))
    with patch(VOLCENGINE_HTTP_CLIENT, return_value=http):
        return await hop_verdict(failing_hop_config("volcengine_doubao"), lambda: http.post.await_count)


_ROWS: list[tuple[str, dict[str, object], HopVerdict]] = [
    # The account's own state: no quota or points left, no access, a package the request does not fit. Every request
    # meets the same answer until the owner acts, so the credential rests for the long cooldown and nothing is retried.
    ("10403_account_or_permission", envelope("10403", "Access denied for this account"), HopVerdict(1, DEPLETED)),
    ("10406_free_quota_used_up", envelope("10406", "Free quota exhausted"), HopVerdict(1, DEPLETED)),
    (
        "10408_search_type_not_in_package",
        envelope("10408", "Package does not support this search type"),
        HopVerdict(1, DEPLETED),
    ),
    (
        "10409_package_or_key_mismatch",
        envelope("10409", "Package does not support this search type, check the key"),
        HopVerdict(1, DEPLETED),
    ),
    (
        "10412_daily_or_monthly_quota",
        envelope("10412", "Daily or monthly quota exhausted for the subscription"),
        HopVerdict(1, DEPLETED),
    ),
    (
        "10412_points_balance",
        envelope("10412", "Insufficient points balance for this search"),
        HopVerdict(1, DEPLETED),
    ),
    # The service itself failed: ask again.
    ("10500_internal_error", envelope("10500", "Internal error, retry later"), HopVerdict(3, HEALTHY)),
    ("10501_busy", envelope("10501", "Service busy, retry later"), HopVerdict(3, HEALTHY)),
    # Not in the provider's documented codes and not in the table: its words say nothing about the account or the load.
    ("10407_not_in_the_error_page", envelope("10407", "Concurrency limit reached"), HopVerdict(1, HEALTHY)),
    # The request rate: the short cooldown, whichever of the code fields carries the number.
    ("700429_digits_in_code", envelope("700429", "Too many requests"), HopVerdict(1, RATE_LIMITED)),
    (
        "700429_qps_variant",
        envelope("rate_limit_exceeded", "Request rate limit exceeded", code_n=700429),
        HopVerdict(1, RATE_LIMITED),
    ),
    (
        "700901_key_unknown",
        envelope("invalid_api_key", "invalid api key", code_n=700901),
        HopVerdict(1, HEALTHY, terminal=True),
    ),
]


@pytest.mark.parametrize(
    ("body", "expected"),
    [pytest.param(body, expected, id=name) for name, body, expected in _ROWS],
)
async def test_a_volcengine_envelope_gets_the_verdict_its_row_records(
    body: dict[str, object], expected: HopVerdict
) -> None:
    assert await envelope_verdict(body) == expected
