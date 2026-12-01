"""One OpenAPI service: its endpoints, the direct tools, the structured call and the token estimate that routes it."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from myrm_agent_harness.toolkits.mcp.structured_tool import SafeStructuredTool
from myrm_agent_harness.toolkits.openapi_bridge.config import OpenAPIServiceConfig, ParsedEndpoint
from myrm_agent_harness.toolkits.openapi_bridge.errors import OpenAPICallError, OpenAPIHttpError
from myrm_agent_harness.toolkits.openapi_bridge.service import OpenAPIService
from myrm_agent_harness.toolkits.openapi_bridge.spec_parser import ParsedSpec
from myrm_agent_harness.utils.token_estimation import estimate_tools_schema_tokens

from .conftest import Reply

if TYPE_CHECKING:
    from .conftest import Wire

_LIST = ParsedEndpoint(
    operation_id="listPets",
    method="GET",
    path="/pets",
    summary="List pets",
    param_schema={"type": "object", "properties": {"limit": {"type": "integer"}}},
    query_param_keys={"limit"},
    response_schema={"type": "array", "items": {"type": "object"}},
)
_GET = ParsedEndpoint(
    operation_id="getPet",
    method="GET",
    path="/pets/{id}",
    summary="Get a pet",
    param_schema={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    path_param_keys={"id"},
)
_CREATE = ParsedEndpoint(
    operation_id="createPet",
    method="POST",
    path="/pets",
    summary="Create a pet",
    param_schema={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
)
_OLD = ParsedEndpoint(operation_id="oldPet", method="GET", path="/old", deprecated=True)


def _spec(base_url: str = "https://pets.example.com") -> ParsedSpec:
    return ParsedSpec(title="Pets", base_url=base_url, endpoints=[_LIST, _GET, _CREATE, _OLD])


def _config(**fields: object) -> OpenAPIServiceConfig:
    return OpenAPIServiceConfig(name="pets", spec_content="{}", **fields)  # type: ignore[arg-type]


class TestEndpointsOfTheService:
    def test_a_deprecated_endpoint_is_never_offered(self):
        service = OpenAPIService(_config(), _spec())

        assert [tool.name for tool in service.script_descriptions()] == ["listPets", "getPet", "createPet"]

    def test_the_selection_limits_the_endpoints(self):
        service = OpenAPIService(_config(selected_endpoints=["getPet", "oldPet"]), _spec())

        assert [tool.name for tool in service.script_descriptions()] == ["getPet"]

    def test_direct_tools_are_namespaced_by_service_and_script_functions_are_bare(self):
        service = OpenAPIService(_config(), _spec())

        assert [tool.name for tool in service.direct_descriptions()] == [
            "pets_listPets",
            "pets_getPet",
            "pets_createPet",
        ]
        assert [tool.name for tool in service.script_descriptions()] == ["listPets", "getPet", "createPet"]

    def test_the_endpoint_count_is_what_the_user_selection_and_deprecation_leave(self):
        assert OpenAPIService(_config(), _spec()).endpoint_count == 3
        assert OpenAPIService(_config(selected_endpoints=["getPet", "oldPet"]), _spec()).endpoint_count == 1
        assert OpenAPIService(_config(selected_endpoints=["nonexistent"]), _spec()).endpoint_count == 0

    def test_the_description_is_the_one_the_user_wrote(self):
        assert OpenAPIService(_config(description="Our pet store"), _spec()).description == "Our pet store"
        assert OpenAPIService(_config(), _spec()).description == ""

    def test_a_service_without_any_base_url_is_refused(self):
        with pytest.raises(ValueError, match="No base URL available for service 'pets'"):
            OpenAPIService(_config(), _spec(base_url=""))

    async def test_the_configured_base_url_overrides_the_spec(self, wire: Callable[..., Wire]):
        sent = wire(Reply(200, "[]"))

        await OpenAPIService(_config(base_url="https://override.example.com"), _spec()).call("listPets", {})

        assert sent.sent[0].url == "https://override.example.com/pets"


class TestDirectTools:
    def test_one_safe_structured_tool_per_endpoint_with_the_endpoint_schema(self):
        tools = OpenAPIService(_config(), _spec()).direct_tools()

        assert all(isinstance(tool, SafeStructuredTool) for tool in tools)
        assert {tool.name: tool.args_schema for tool in tools}["pets_getPet"] == _GET.param_schema

    def test_a_tool_without_parameters_declares_an_empty_object_schema(self):
        spec = ParsedSpec(
            base_url="https://pets.example.com",
            endpoints=[ParsedEndpoint(operation_id="ping", method="GET", path="/ping")],
        )

        (tool,) = OpenAPIService(_config(), spec).direct_tools()

        assert tool.args_schema == {"type": "object", "properties": {}}

    async def test_a_direct_tool_answers_with_text(self, wire: Callable[..., Wire]):
        wire(Reply(200, '{"id": 7}'))
        tools = {tool.name: tool for tool in OpenAPIService(_config(), _spec()).direct_tools()}

        assert await tools["pets_getPet"].ainvoke({"id": "7"}) == '{\n  "id": 7\n}'

    async def test_a_direct_tool_reports_a_failure_as_text(self, wire: Callable[..., Wire]):
        wire(Reply(404, '{"error": "no such pet"}'))
        tools = {tool.name: tool for tool in OpenAPIService(_config(), _spec()).direct_tools()}

        result = await tools["pets_getPet"].ainvoke({"id": "9"})

        assert isinstance(result, str) and result.startswith("Error 404:")


class TestSchemaTokenEstimate:
    def test_the_estimate_equals_what_the_built_tools_measure(self):
        service = OpenAPIService(_config(), _spec())

        assert service.direct_schema_tokens() == estimate_tools_schema_tokens(service.direct_tools())

    def test_the_estimate_follows_the_selection(self):
        everything = OpenAPIService(_config(), _spec()).direct_schema_tokens()
        one = OpenAPIService(_config(selected_endpoints=["getPet"]), _spec()).direct_schema_tokens()

        assert 0 < one < everything

    def test_a_service_with_no_endpoint_costs_nothing(self):
        service = OpenAPIService(_config(selected_endpoints=["oldPet"]), _spec())

        assert service.direct_schema_tokens() == 0


class TestStructuredCall:
    async def test_the_parsed_response_comes_back(self, wire: Callable[..., Wire]):
        wire(Reply(200, '[{"id": 1}]'))

        assert await OpenAPIService(_config(), _spec()).call("listPets", {"limit": 5}) == [{"id": 1}]

    async def test_arguments_become_the_same_request_as_through_the_direct_tool(self, wire: Callable[..., Wire]):
        sent = wire(Reply(200, "{}"), Reply(200, "{}"))
        service = OpenAPIService(_config(), _spec())
        arguments = {"limit": "5"}

        await service.call("listPets", arguments)
        await {tool.name: tool for tool in service.direct_tools()}["pets_listPets"].ainvoke(arguments)

        first, second = sent.sent
        assert (first.method, first.url, first.params, first.body) == (
            second.method,
            second.url,
            second.params,
            second.body,
        )
        assert first.params == {"limit": "5"}

    async def test_a_path_argument_fills_the_url(self, wire: Callable[..., Wire]):
        sent = wire(Reply(200, '{"id": 9}'))

        await OpenAPIService(_config(), _spec()).call("getPet", {"id": "9"})

        assert sent.sent[0].url == "https://pets.example.com/pets/9"

    async def test_a_body_field_reaches_the_request_body(self, wire: Callable[..., Wire]):
        sent = wire(Reply(201, '{"id": 3}'))

        await OpenAPIService(_config(), _spec()).call("createPet", {"name": "Rex"})

        assert (sent.sent[0].method, sent.sent[0].body) == ("POST", {"name": "Rex"})

    async def test_an_error_status_is_raised(self, wire: Callable[..., Wire]):
        wire(Reply(404, '{"error": "no such pet"}'))

        with pytest.raises(OpenAPIHttpError) as raised:
            await OpenAPIService(_config(), _spec()).call("getPet", {"id": "9"})

        assert (raised.value.status, raised.value.body) == (404, {"error": "no such pet"})

    async def test_an_unknown_operation_is_refused_without_a_request(self, wire: Callable[..., Wire]):
        sent = wire(Reply(200, "{}"))

        with pytest.raises(OpenAPICallError, match="Unknown operation 'nope' of service 'pets'"):
            await OpenAPIService(_config(), _spec()).call("nope", {})

        assert sent.sent == []

    async def test_a_deprecated_operation_cannot_be_called(self, wire: Callable[..., Wire]):
        wire(Reply(200, "{}"))

        with pytest.raises(OpenAPICallError, match="Unknown operation 'oldPet'"):
            await OpenAPIService(_config(), _spec()).call("oldPet", {})

    async def test_an_operation_outside_the_selection_cannot_be_called(self, wire: Callable[..., Wire]):
        wire(Reply(200, "{}"))
        service = OpenAPIService(_config(selected_endpoints=["listPets"]), _spec())

        with pytest.raises(OpenAPICallError, match="Unknown operation 'createPet'"):
            await service.call("createPet", {"name": "Rex"})

    async def test_arguments_that_cannot_form_a_request_are_a_call_error(self, wire: Callable[..., Wire]):
        sent = wire(Reply(200, "{}"))
        service = OpenAPIService(_config(), _spec())

        with pytest.raises(OpenAPICallError, match="Cannot merge field 'name' into a non-object request body"):
            await service.call("createPet", {"body": [1], "name": "x"})

        assert sent.sent == []


class TestCallBudget:
    @pytest.mark.parametrize(("timeout", "retries", "seconds"), [(30.0, 2, 120.0), (10.0, 0, 20.0), (5.0, 5, 35.0)])
    def test_every_send_may_time_out_and_one_credential_resend_follows(
        self, timeout: float, retries: int, seconds: float
    ):
        service = OpenAPIService(_config(request_timeout=timeout, max_retries=retries), _spec())

        assert service.call_budget_seconds == seconds
