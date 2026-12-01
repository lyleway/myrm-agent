"""OpenAPI services of a chosen size, behind a stand-in bridge, for the routing and builder tests.

[INPUT]
- toolkits.openapi_bridge::OpenAPIService, OpenAPIServiceConfig, ParsedEndpoint, ParsedSpec (POS: the service a spec becomes)
- agent._factory.direct_budget::AGGREGATE_DIRECT_TOKEN_BUDGET (POS: the Turn1 direct schema budget)

[OUTPUT]
- service: a real service of N endpoints whose schemas have a known size
- endpoints_to_exceed_budget: how many such endpoints do not fit the direct budget together
- endpoints_filling: how many such endpoints fill a share of the direct budget
- bridge_of: a stand-in for ``OpenAPIBridge`` that hands out prepared services (or raises) by service name
- raw_config: the dict an agent spec carries for a service

[POS]
Pytest-only support: the services are real (their token estimates are the ones routing reads), only the spec fetch is
replaced.
"""

from __future__ import annotations

from collections.abc import Mapping
from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.agent._factory.direct_budget import AGGREGATE_DIRECT_TOKEN_BUDGET
from myrm_agent_harness.toolkits.openapi_bridge import (
    OpenAPIService,
    OpenAPIServiceConfig,
    ParsedEndpoint,
    ParsedSpec,
)

_FIELDS_PER_ENDPOINT = 8


def _endpoint(index: int) -> ParsedEndpoint:
    fields = {f"field_{n}": {"type": "string", "description": "y" * 200} for n in range(_FIELDS_PER_ENDPOINT)}
    return ParsedEndpoint(
        operation_id=f"op{index}",
        method="GET",
        path=f"/op{index}",
        summary="x" * 80,
        param_schema={"type": "object", "properties": fields},
        query_param_keys=set(fields),
    )


def service(name: str, endpoints: int, **fields: object) -> OpenAPIService:
    """A real service of *endpoints* heavy endpoints."""
    config = OpenAPIServiceConfig(name=name, spec_content="{}", **fields)  # type: ignore[arg-type]
    spec = ParsedSpec(
        title=name, base_url="https://api.example.com", endpoints=[_endpoint(n) for n in range(endpoints)]
    )
    return OpenAPIService(config, spec)


def endpoints_to_exceed_budget() -> int:
    """The smallest endpoint count that no longer fits the direct budget, sized from the live budget so retuning it
    cannot silently disarm a test."""
    return AGGREGATE_DIRECT_TOKEN_BUDGET // service("probe", 1).direct_schema_tokens() + 1


def endpoints_filling(share: float) -> int:
    """The endpoint count whose schemas cost about *share* of the direct budget (at least one)."""
    return max(1, round(AGGREGATE_DIRECT_TOKEN_BUDGET * share / service("probe", 1).direct_schema_tokens()))


def raw_config(name: str, *, enabled: bool = True) -> dict[str, object]:
    return {"name": name, "enabled": enabled, "spec_url": f"https://api.example.com/{name}.json"}


def bridge_of(outcomes: Mapping[str, OpenAPIService | Exception]) -> MagicMock:
    """A stand-in bridge: loading the service named ``n`` yields (or raises) ``outcomes[n]``."""

    async def load(config: OpenAPIServiceConfig) -> OpenAPIService:
        outcome = outcomes[config.name]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    bridge = MagicMock()
    bridge.load_service = AsyncMock(side_effect=load)
    return bridge
