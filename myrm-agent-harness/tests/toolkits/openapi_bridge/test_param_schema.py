"""Tests for openapi_bridge.param_schema module.

Validates the edge-case branches of extract_endpoint_params: malformed
parameter entries, request-body media fallbacks, and unresolvable refs.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.openapi_bridge.param_schema import (
    extract_endpoint_params,
    lookup_ref_target,
)


def _empty_operation() -> dict[str, object]:
    return {"operationId": "op", "responses": {"200": {"description": "OK"}}}


class TestParameterSanitization:
    """Test parameter skipping and classification edge cases."""

    def test_non_dict_param_entry_skipped(self):
        operation = _empty_operation()
        operation["parameters"] = ["not-a-dict", {"name": "q", "in": "query", "schema": {"type": "string"}}]
        schema, path_keys, query_keys = extract_endpoint_params(operation, {}, is_swagger_2=False)
        assert "q" in (schema or {}).get("properties", {})
        assert query_keys == {"q"}
        assert path_keys == set()

    def test_header_param_and_empty_name_skipped(self):
        operation = _empty_operation()
        operation["parameters"] = [
            {"name": "X-Auth", "in": "header", "schema": {"type": "string"}},
            {"name": "", "in": "query", "schema": {"type": "string"}},
        ]
        schema, _, query_keys = extract_endpoint_params(operation, {}, is_swagger_2=False)
        assert schema is None
        assert query_keys == set()

    def test_empty_param_list_returns_none(self):
        schema, _, _ = extract_endpoint_params(_empty_operation(), {}, is_swagger_2=False)
        assert schema is None


class TestRequestBodyFallbacks:
    """Test request-body media selection fallbacks."""

    def test_content_not_dict_ignored(self):
        operation = _empty_operation()
        operation["requestBody"] = {"content": ["not-a-dict"]}
        schema, _, _ = extract_endpoint_params(operation, {}, is_swagger_2=False)
        assert schema is None

    def test_wildcard_media_fallback(self):
        operation = _empty_operation()
        operation["requestBody"] = {"content": {"*/*": {"schema": {"type": "string"}}}}
        schema, _, _ = extract_endpoint_params(operation, {}, is_swagger_2=False)
        assert schema is not None
        body_prop = schema["properties"]["body"]
        assert body_prop.get("type") == "string"

    def test_non_json_media_fallback(self):
        operation = _empty_operation()
        operation["requestBody"] = {"content": {"application/xml": {"schema": {"type": "object"}}}}
        schema, _, _ = extract_endpoint_params(operation, {}, is_swagger_2=False)
        assert schema is not None
        assert "body" in schema["properties"]

    def test_media_without_schema_ignored(self):
        operation = _empty_operation()
        operation["requestBody"] = {"content": {"application/json": {}}}
        schema, _, _ = extract_endpoint_params(operation, {}, is_swagger_2=False)
        assert schema is None


class TestRefEdgeCases:
    """Test ref resolution edge cases."""

    def test_unresolvable_pointer_returns_none(self):
        assert lookup_ref_target("#/components/schemas/Missing", {}) is None

    def test_non_local_ref_returns_none(self):
        assert lookup_ref_target("https://example.com/schema.json#/X", {}) is None

    def test_nested_pointer_missing_branch_returns_none(self):
        container = {"components": {"schemas": {"A": {"properties": {"b": {"type": "string"}}}}}}
        assert lookup_ref_target("#/components/schemas/A/properties/c", container) is None

    def test_nested_pointer_non_dict_returns_none(self):
        container = {"components": {"schemas": {"A": "not-a-dict"}}}
        assert lookup_ref_target("#/components/schemas/A", container) is None

    def test_schema_ref_to_components_schemas_inlined(self):
        operation = _empty_operation()
        operation["requestBody"] = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Order"}}}}
        components = {"schemas": {"Order": {"type": "object", "properties": {"id": {"type": "integer"}}}}}
        schema, _, _ = extract_endpoint_params(operation, {}, is_swagger_2=False, components=components)
        assert schema is not None
        assert "$ref" not in repr(schema)
        assert "id" in schema["properties"]

    def test_request_body_ref_to_missing_bucket_degrades(self):
        operation = _empty_operation()
        operation["requestBody"] = {"$ref": "#/components/requestBodies/OrderBody"}
        schema, _, _ = extract_endpoint_params(operation, {}, is_swagger_2=False)
        assert schema is None


def _property(parameter: dict[str, object], *, swagger_2: bool = False, definitions: dict[str, object] | None = None):
    operation = _empty_operation()
    operation["parameters"] = [{"name": "p", "in": "query", **parameter}]
    schema, _, _ = extract_endpoint_params(operation, {}, is_swagger_2=swagger_2, definitions=definitions)
    assert schema is not None
    return schema["properties"]["p"]


class TestParameterFacts:
    """What a parameter says about itself reaches the model, whichever spec version declares it."""

    def test_openapi3_description_on_the_parameter_joins_the_schema(self):
        prop = _property({"description": " Only pets born after this day ", "schema": {"type": "string"}})

        assert prop == {"type": "string", "description": "Only pets born after this day"}

    def test_a_description_inside_the_schema_wins(self):
        prop = _property({"description": "outer", "schema": {"type": "string", "description": "inner"}})

        assert prop["description"] == "inner"

    def test_openapi3_examples_map_becomes_a_list_of_values(self):
        prop = _property(
            {
                "schema": {"type": "string"},
                "examples": {"a": {"summary": "x", "value": "2024-01-01"}, "b": {"value": "2025-02-02"}},
            }
        )

        assert prop["examples"] == ["2024-01-01", "2025-02-02"]

    def test_example_and_examples_are_both_kept_up_to_the_limit(self):
        prop = _property(
            {
                "schema": {"type": "integer"},
                "examples": {"a": {"value": 1}, "b": {"value": 2}, "c": {"value": 3}},
                "example": 4,
            }
        )

        assert prop["examples"] == [1, 2, 3]

    def test_a_null_or_oversized_example_is_dropped(self):
        prop = _property(
            {
                "schema": {"type": "string"},
                "examples": {"a": {"value": None}, "b": {"value": "y" * 500}},
                "example": "ok",
            }
        )

        assert prop["examples"] == ["ok"]

    def test_examples_with_nothing_usable_add_no_key(self):
        prop = _property({"schema": {"type": "string"}, "example": None})

        assert "examples" not in prop

    def test_examples_inside_the_schema_are_kept(self):
        prop = _property({"schema": {"type": "string", "examples": ["inner"]}, "example": "outer"})

        assert prop == {"type": "string", "examples": ["inner"]}

    def test_an_example_inside_the_schema_is_not_duplicated(self):
        prop = _property({"schema": {"type": "string", "example": "inner"}, "example": "outer"})

        assert prop == {"type": "string", "example": "inner"}

    def test_swagger2_keywords_on_the_parameter_survive(self):
        prop = _property(
            {
                "type": "integer",
                "format": "int32",
                "default": 20,
                "minimum": 1,
                "maximum": 100,
                "description": "Page size",
                "x-example": 50,
            },
            swagger_2=True,
        )

        assert prop == {
            "type": "integer",
            "format": "int32",
            "default": 20,
            "minimum": 1,
            "maximum": 100,
            "description": "Page size",
            "examples": [50],
        }

    def test_swagger2_array_parameter_keeps_its_items_and_enum(self):
        prop = _property(
            {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}, "collectionFormat": "csv"},
            swagger_2=True,
        )

        assert prop == {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}}

    def test_swagger2_parameter_without_a_type_defaults_to_string(self):
        assert _property({"description": "free text"}, swagger_2=True) == {
            "type": "string",
            "description": "free text",
        }

    def test_swagger2_x_nullable_marks_the_schema_nullable(self):
        assert _property({"type": "string", "x-nullable": True}, swagger_2=True)["nullable"] is True

    def test_a_reference_inside_a_swagger2_parameter_is_resolved(self):
        prop = _property(
            {"type": "array", "items": {"$ref": "#/definitions/Status"}},
            swagger_2=True,
            definitions={"Status": {"type": "string", "enum": ["open", "closed"]}},
        )

        assert prop["items"] == {"type": "string", "enum": ["open", "closed"]}
