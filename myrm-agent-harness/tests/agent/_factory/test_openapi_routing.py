"""Which of the OpenAPI services an agent names load, and what stops the assembly when none does."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.agent._factory.openapi_routing import load_openapi_services
from myrm_agent_harness.agent.config.exceptions import ConfigIncompleteError
from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIService
from tests.support.openapi_services import bridge_of, raw_config, service

_BRIDGE = "myrm_agent_harness.toolkits.openapi_bridge.OpenAPIBridge"


async def _load(bridge: MagicMock, *names: str, disabled: tuple[str, ...] = ()) -> list[OpenAPIService]:
    configs = [raw_config(name) for name in names] + [raw_config(name, enabled=False) for name in disabled]
    with patch(_BRIDGE, return_value=bridge):
        return await load_openapi_services(configs)


class TestServicesThatLoad:
    async def test_the_enabled_services_come_back_in_the_order_of_their_configs(self):
        loaded = await _load(bridge_of({"alpha": service("alpha", 2), "beta": service("beta", 1)}), "beta", "alpha")

        assert [loaded_service.name for loaded_service in loaded] == ["beta", "alpha"]

    async def test_no_service_configured_loads_nothing(self):
        assert await _load(bridge_of({})) == []

    async def test_a_disabled_service_is_never_loaded(self):
        bridge = bridge_of({"on": service("on", 1)})

        loaded = await _load(bridge, "on", disabled=("off",))

        assert [call.args[0].name for call in bridge.load_service.await_args_list] == ["on"]
        assert [loaded_service.name for loaded_service in loaded] == ["on"]

    async def test_a_service_that_fails_to_load_is_skipped_when_another_loads(self):
        bridge = bridge_of({"bad": ValueError("bad spec"), "good": service("good", 1)})

        loaded = await _load(bridge, "bad", "good")

        assert [loaded_service.name for loaded_service in loaded] == ["good"]

    async def test_a_service_with_no_endpoint_is_skipped_when_another_loads(self):
        empty = service("empty", 2, selected_endpoints=["nonexistent_operation"])

        loaded = await _load(bridge_of({"empty": empty, "good": service("good", 1)}), "empty", "good")

        assert [loaded_service.name for loaded_service in loaded] == ["good"]


class TestServicesThatDoNotLoad:
    @pytest.mark.parametrize("failure", ["the-load-raises", "no-endpoint-left"])
    async def test_enabled_services_that_yield_no_endpoint_stop_the_assembly(self, failure: str):
        outcome = (
            ValueError("Invalid spec URL")
            if failure == "the-load-raises"
            else service("svc", 2, selected_endpoints=["nonexistent_operation"])
        )

        with pytest.raises(ConfigIncompleteError) as raised:
            await _load(bridge_of({"svc": outcome}), "svc")

        error = raised.value
        assert error.error_code == "openapi_load_failed"
        assert set(error.user_friendly_message) == {"en", "zh"}
        assert "1 enabled OpenAPI service(s) produced 0 tools" in error.technical_details

    async def test_the_refusal_counts_every_enabled_service(self):
        with pytest.raises(ConfigIncompleteError) as raised:
            await _load(bridge_of({"a": ValueError("x"), "b": ValueError("y")}), "a", "b")

        assert "2 enabled OpenAPI service(s) produced 0 tools" in raised.value.technical_details

    async def test_only_disabled_services_are_not_an_error(self):
        bridge = bridge_of({})

        loaded = await _load(bridge, disabled=("off",))

        bridge.load_service.assert_not_called()
        assert loaded == []
