"""Request mapping of an OpenAPI endpoint: flat arguments become the parts of one HTTP request.

A direct tool and a script call of the same endpoint share this mapping, so one argument set is always one request.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.openapi_bridge.config import ParsedEndpoint
from myrm_agent_harness.toolkits.openapi_bridge.request_mapping import (
    RequestParts,
    serialize_query_value,
    split_arguments,
)


def _endpoint(
    method: str = "POST",
    path: str = "/items",
    *,
    properties: dict[str, object] | None = None,
    path_keys: set[str] | None = None,
    query_keys: set[str] | None = None,
) -> ParsedEndpoint:
    return ParsedEndpoint(
        operation_id="op",
        method=method,
        path=path,
        param_schema={"type": "object", "properties": properties} if properties else None,
        path_param_keys=path_keys or set(),
        query_param_keys=query_keys or set(),
    )


class TestDeclaredParameters:
    def test_each_declared_field_goes_to_its_place(self):
        endpoint = _endpoint(
            path="/shops/{shop}/items",
            properties={
                "shop": {"type": "string"},
                "limit": {"type": "integer"},
                "name": {"type": "string"},
                "price": {"type": "number"},
            },
            path_keys={"shop"},
            query_keys={"limit"},
        )

        parts = split_arguments(endpoint, {"shop": "acme", "limit": "25", "name": "pen", "price": 1.5})

        assert parts == RequestParts({"shop": "acme"}, {"limit": "25"}, {"name": "pen", "price": 1.5})

    def test_a_path_parameter_the_spec_left_undeclared_still_fills_the_url(self):
        endpoint = _endpoint("GET", "/pets/{id}", properties={"q": {"type": "string"}}, query_keys={"q"})

        assert split_arguments(endpoint, {"id": 7, "q": "x"}) == RequestParts({"id": "7"}, {"q": "x"}, None)

    def test_a_null_query_value_is_not_sent(self):
        endpoint = _endpoint("GET", properties={"q": {"type": "string"}}, query_keys={"q"})

        assert split_arguments(endpoint, {"q": None}) == RequestParts({}, {}, None)

    def test_a_string_number_is_coerced_by_the_declared_type(self):
        endpoint = _endpoint("GET", properties={"limit": {"type": "integer"}}, query_keys={"limit"})

        assert split_arguments(endpoint, {"limit": "25"}).query_params == {"limit": "25"}

    def test_a_stringified_array_is_parsed_before_it_is_sent(self):
        endpoint = _endpoint(
            "GET", properties={"ids": {"type": "array", "items": {"type": "integer"}}}, query_keys={"ids"}
        )

        assert split_arguments(endpoint, {"ids": "[1, 2]"}).query_params == {"ids": "[1,2]"}

    def test_a_field_with_no_declared_place_is_a_body_field_even_on_a_get(self):
        endpoint = _endpoint(
            "GET", properties={"limit": {"type": "integer"}, "extra": {"type": "string"}}, query_keys={"limit"}
        )

        assert split_arguments(endpoint, {"limit": 1, "extra": "x"}) == RequestParts({}, {"limit": "1"}, {"extra": "x"})


class TestWholeBody:
    @pytest.mark.parametrize("name", ["body", "_body", "request_body"])
    def test_an_object_under_any_body_name_is_the_request_body(self, name: str):
        endpoint = _endpoint(properties={name: {"type": "object"}})

        assert split_arguments(endpoint, {name: {"id": 1}}).body == {"id": 1}

    @pytest.mark.parametrize("name", ["body", "_body", "request_body"])
    def test_a_body_name_works_without_a_declared_schema(self, name: str):
        assert split_arguments(_endpoint(), {name: [1, 2]}).body == [1, 2]

    def test_a_stringified_object_is_parsed(self):
        assert split_arguments(_endpoint(), {"body": '{"id": 42}'}).body == {"id": 42}

    def test_a_stringified_array_is_parsed(self):
        assert split_arguments(_endpoint(), {"body": "[1, 2]"}).body == [1, 2]

    @pytest.mark.parametrize("text", ["plain words", "42", '"quoted"', "{broken"])
    def test_any_other_string_is_sent_verbatim(self, text: str):
        assert split_arguments(_endpoint(), {"body": text}).body == text

    def test_a_primitive_body_is_sent_as_it_is(self):
        assert split_arguments(_endpoint(), {"body": 42}).body == 42

    def test_a_field_cannot_join_a_body_that_is_not_an_object(self):
        with pytest.raises(TypeError, match="Cannot merge field 'name' into a non-object request body"):
            split_arguments(_endpoint(), {"body": [1], "name": "x"})


class TestUndeclaredSchema:
    @pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "DELETE"])
    def test_a_bodyless_method_sends_fields_in_the_query(self, method: str):
        assert split_arguments(_endpoint(method), {"a": 1, "b": "x"}) == RequestParts({}, {"a": "1", "b": "x"}, None)

    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH"])
    def test_a_writing_method_sends_fields_in_the_body(self, method: str):
        assert split_arguments(_endpoint(method), {"a": 1, "b": "x"}) == RequestParts({}, {}, {"a": 1, "b": "x"})

    def test_a_null_field_is_not_a_query_value(self):
        assert split_arguments(_endpoint("GET"), {"a": None, "b": 1}).query_params == {"b": "1"}

    def test_a_null_field_stays_in_a_body(self):
        assert split_arguments(_endpoint("POST"), {"a": None}).body == {"a": None}


class TestQueryValues:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            (True, "true"),
            (False, "false"),
            (5, "5"),
            (1.5, "1.5"),
            ("x y", "x y"),
            ({"a": 1}, '{"a":1}'),
            ([1, "b"], '[1,"b"]'),
            ({"name": "ünï"}, '{"name":"ünï"}'),
        ],
    )
    def test_a_value_serializes_for_the_url(self, value: object, text: str):
        assert serialize_query_value(value) == text
