"""The generated workload: deterministic, spans every server, and its nested facts are findable and unique."""

from __future__ import annotations

import json
import re

import pytest

from myrm_agent_harness.toolkits.mcp.schema.normalize import flatten_deep_schema
from tests.performance.ptc_bench.catalog import (
    QUERY_KINDS,
    SURFACE_SIZE,
    build_catalog,
    build_nested_tools,
    build_queries,
)
from tests.performance.ptc_bench.openapi_spec import build_openapi_spec
from tests.performance.ptc_bench.vocabulary import SERVERS


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


class TestCatalog:
    def test_the_surface_holds_ten_servers_and_840_tools(self) -> None:
        assert SURFACE_SIZE == 840
        assert {tool.server for tool in build_catalog(SURFACE_SIZE)} == set(SERVERS)
        assert len(SERVERS) == 10

    def test_tool_names_are_unique_within_a_server(self) -> None:
        names = [(tool.server, tool.name) for tool in build_catalog(SURFACE_SIZE)]
        assert len(set(names)) == SURFACE_SIZE

    def test_a_small_catalog_still_spans_every_server(self) -> None:
        assert {tool.server for tool in build_catalog(100)} == set(SERVERS)

    def test_a_catalog_is_a_prefix_of_a_larger_one(self) -> None:
        assert build_catalog(300)[:100] == build_catalog(100)

    def test_two_builds_are_equal(self) -> None:
        assert build_catalog(120) == build_catalog(120)

    @pytest.mark.parametrize("size", [0, -1, SURFACE_SIZE + 1])
    def test_a_size_outside_the_surface_is_refused(self, size: int) -> None:
        with pytest.raises(ValueError):
            build_catalog(size)

    def test_names_follow_the_style_of_their_server(self) -> None:
        for tool in build_catalog(SURFACE_SIZE):
            assert ("_" in tool.name) == (tool.style == "snake")


class TestQueries:
    def test_every_tool_gets_one_query_of_every_kind(self) -> None:
        catalog = build_catalog(300)
        queries = build_queries(catalog)
        assert len(queries) == len(catalog) * len(QUERY_KINDS)
        for kind in QUERY_KINDS:
            assert sum(query.kind == kind for query in queries) == len(catalog)

    def test_the_gold_server_is_a_server_of_the_catalog(self) -> None:
        catalog = build_catalog(300)
        servers = {tool.server for tool in catalog}
        assert {query.gold_server for query in build_queries(catalog)} <= servers

    def test_the_mixed_query_names_the_noun_in_the_number_the_tool_name_uses(self) -> None:
        catalog = build_catalog(SURFACE_SIZE)
        mixed = [query for query in build_queries(catalog) if query.kind == "zh_en"]
        assert len(mixed) == len(catalog)
        for tool, query in zip(catalog, mixed, strict=True):
            _, middle, action = query.text.split("/")
            noun = middle.rsplit(" ", 1)[0]
            assert _letters(tool.name) == _letters(action + noun), (tool.name, query.text)

    def test_the_identifier_query_is_the_tool_name(self) -> None:
        catalog = build_catalog(100)
        names = {tool.name for tool in catalog}
        assert all(query.text in names for query in build_queries(catalog) if query.kind == "ident")

    def test_chinese_queries_carry_chinese_and_mixed_queries_both_languages(self) -> None:
        queries = build_queries(build_catalog(100))
        assert all(any("\u4e00" <= ch <= "\u9fff" for ch in q.text) for q in queries if q.kind in ("zh", "zh_en"))
        assert all("/" in q.text for q in queries if q.kind == "zh_en")
        assert not any(any("\u4e00" <= ch <= "\u9fff" for ch in q.text) for q in queries if q.kind in ("en", "ident"))

    def test_two_builds_are_equal(self) -> None:
        assert build_queries(build_catalog(200)) == build_queries(build_catalog(200))


class TestNestedTools:
    def test_every_fact_token_is_unique_across_the_set(self) -> None:
        tokens = [fact.token for item in build_nested_tools(10) for fact in item.facts]
        assert len(tokens) == len(set(tokens))

    def test_a_fact_token_is_in_its_own_schema_and_in_no_other(self) -> None:
        nested = build_nested_tools(4)
        schemas = [json.dumps(item.tool.input_schema) for item in nested]
        for index, item in enumerate(nested):
            for fact in item.facts:
                holders = [i for i, text in enumerate(schemas) if fact.token in text]
                assert holders == [index], fact

    def test_the_deep_family_is_flattened_by_the_mcp_pipeline_and_the_shallow_one_is_not(self) -> None:
        for item in build_nested_tools(3):
            _, meta = flatten_deep_schema(item.tool.input_schema)
            kinds = {fact.kind for fact in item.facts}
            assert meta.was_flattened == ("deep" in kinds)
            assert ("shallow" in kinds) != ("deep" in kinds)

    def test_both_families_carry_items_enums_and_examples(self) -> None:
        for item in build_nested_tools(2):
            assert {"top", "described", "item", "enum", "example"} <= {fact.kind for fact in item.facts}


class TestOpenApiSpec:
    def test_one_operation_per_tool_and_every_body_reference_resolves(self) -> None:
        document = json.loads(build_openapi_spec(60))
        operations = [op for item in document["paths"].values() for op in item.values()]
        assert sorted(op["operationId"] for op in operations) == sorted(tool.name for tool in build_catalog(60))
        components = document["components"]["schemas"]
        for operation in operations:
            body = operation.get("requestBody")
            if body is not None:
                reference = body["content"]["application/json"]["schema"]["$ref"]
                assert reference.removeprefix("#/components/schemas/") in components
