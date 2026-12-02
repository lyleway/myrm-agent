"""What an endpoint looks like to a reader: its name, description, input schema and output shape."""

from __future__ import annotations

from myrm_agent_harness.toolkits.openapi_bridge.config import ParsedEndpoint
from myrm_agent_harness.toolkits.openapi_bridge.endpoint_tool import (
    OUTPUT_SCHEMA_KEY,
    describe_endpoint,
    path_parameter_names,
)


def _endpoint(**fields: object) -> ParsedEndpoint:
    return ParsedEndpoint(operation_id="op", method="GET", path="/pets", **fields)  # type: ignore[arg-type]


class TestDescription:
    def test_the_summary_leads_and_the_route_follows(self):
        assert describe_endpoint("pets_op", _endpoint(summary="List pets")).description == "List pets [GET /pets]"

    def test_without_a_summary_the_first_line_of_the_description_leads(self):
        endpoint = _endpoint(description="Returns every pet.\nSecond paragraph.")

        assert describe_endpoint("pets_op", endpoint).description == "Returns every pet. [GET /pets]"

    def test_a_long_first_line_is_clipped(self):
        description = describe_endpoint("pets_op", _endpoint(description="x" * 300)).description

        assert description == f"{'x' * 200}... [GET /pets]"

    def test_with_neither_only_the_route_is_left(self):
        assert describe_endpoint("pets_op", _endpoint()).description == "[GET /pets]"

    def test_a_blank_description_is_the_same_as_none(self):
        assert describe_endpoint("pets_op", _endpoint(description="\n  ")).description == "[GET /pets]"

    def test_the_summary_wins_over_the_description(self):
        endpoint = _endpoint(summary="S", description="D")

        assert describe_endpoint("pets_op", endpoint).description == "S [GET /pets]"


class TestInputSchema:
    def test_the_spec_schema_is_used_as_declared(self):
        schema = {"type": "object", "properties": {"q": {"type": "string"}}}

        assert describe_endpoint("pets_op", _endpoint(param_schema=schema)).args_schema == schema

    def test_an_endpoint_without_parameters_gets_an_explicit_empty_object(self):
        assert describe_endpoint("pets_op", _endpoint()).args_schema == {"type": "object", "properties": {}}

    def test_each_call_gets_its_own_empty_schema(self):
        first = describe_endpoint("a", _endpoint()).args_schema
        first["properties"] = {"mutated": True}  # type: ignore[index]

        assert describe_endpoint("b", _endpoint()).args_schema == {"type": "object", "properties": {}}

    def test_path_parameters_the_spec_did_not_declare_are_required_strings(self):
        endpoint = ParsedEndpoint(operation_id="op", method="GET", path="/shops/{shop}/pets/{pet}")

        assert describe_endpoint("pets_op", endpoint).args_schema == {
            "type": "object",
            "properties": {
                "pet": {"type": "string", "description": "Path parameter: pet"},
                "shop": {"type": "string", "description": "Path parameter: shop"},
            },
            "required": ["pet", "shop"],
        }


class TestOutputShape:
    def test_the_response_excerpt_rides_under_the_shared_key(self):
        excerpt = {"type": "array", "items": {"type": "string"}}

        tool = describe_endpoint("pets_op", _endpoint(response_schema=excerpt))

        assert tool.metadata == {OUTPUT_SCHEMA_KEY: excerpt}

    def test_no_excerpt_leaves_no_key(self):
        assert describe_endpoint("pets_op", _endpoint()).metadata == {}

    def test_the_shared_key_is_the_one_mcp_tools_use(self):
        assert OUTPUT_SCHEMA_KEY == "mcp_output_schema"


class TestPathParameterNames:
    def test_declared_and_templated_names_are_united(self):
        endpoint = ParsedEndpoint(operation_id="op", method="GET", path="/a/{x}/b/{y}", path_param_keys={"x", "z"})

        assert path_parameter_names(endpoint) == {"x", "y", "z"}
