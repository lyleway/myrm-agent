"""The offline benchmark on real child-process MCP servers: what each arm does to the prompt of a catalog.

Real servers, the production routing and generators, no model and no network. The assertions are the properties a
measurement must have to mean anything; the measured numbers themselves are reported, never pinned.
"""

from __future__ import annotations

import pytest
import pytest_asyncio

from myrm_agent_harness.agent._factory.direct_budget import AGGREGATE_DIRECT_TOKEN_BUDGET
from myrm_agent_harness.agent.security.path_floor import CALL_BUDGET
from tests.performance.ptc_bench.offline import CatalogReport, OfflineReport, run_offline
from tests.performance.ptc_bench.report_text import render_offline
from tests.performance.ptc_bench.vocabulary import SERVERS

pytestmark = pytest.mark.integration

FACT_KINDS = {"top", "described", "deep", "shallow", "item", "enum", "example"}


@pytest_asyncio.fixture(scope="module")
async def report() -> OfflineReport:
    return await run_offline(security=False)


def _catalog(report: OfflineReport, label: str) -> CatalogReport:
    return next(catalog for catalog in report.catalogs if catalog.label == label)


def test_every_catalog_is_measured_under_the_three_arms_in_order(report: OfflineReport) -> None:
    assert [c.label for c in report.catalogs] == [
        "one_server_20",
        "one_server_160",
        "one_server_400",
        "one_server_600",
        "one_server_800",
        "ten_servers_100",
        "ten_servers_300",
        "ten_servers_800",
    ]
    for catalog in report.catalogs:
        assert [volume.arm for volume in catalog.arms] == ["off", "auto", "only"]


def test_one_small_server_is_direct_unless_forced(report: OfflineReport) -> None:
    off, auto, only = _catalog(report, "one_server_20").arms
    assert (off.direct_tools, auto.direct_tools, only.direct_tools) == (20, 20, 0)
    assert (off.ptc_servers, auto.ptc_servers, only.ptc_servers) == (0, 0, 1)


def test_one_large_server_goes_to_ptc_unless_the_off_arm_keeps_it_direct(report: OfflineReport) -> None:
    for label, tools in (("one_server_160", 160), ("one_server_400", 400), ("one_server_800", 800)):
        off, auto, only = _catalog(report, label).arms
        assert off.direct_tools == tools and off.ptc_servers == 0
        assert auto.direct_tools == 0 and auto.ptc_servers == 1
        assert auto.l2_tokens == only.l2_tokens and auto.per_call_tokens == only.per_call_tokens


def test_ten_servers_of_a_hundred_tools_fit_directly_under_auto(report: OfflineReport) -> None:
    off, auto, only = _catalog(report, "ten_servers_100").arms
    assert auto.direct_tools == 100 and auto.ptc_servers == 0 and auto.direct_schema_tokens == off.direct_schema_tokens
    assert only.ptc_servers == 10


@pytest.mark.parametrize("label", ["ten_servers_300", "ten_servers_800"])
def test_auto_demotes_servers_until_the_direct_tools_fit_the_aggregate_budget(
    report: OfflineReport, label: str
) -> None:
    catalog = _catalog(report, label)
    off, auto, only = catalog.arms
    assert off.direct_tools == catalog.tools and off.direct_schema_tokens > AGGREGATE_DIRECT_TOKEN_BUDGET
    assert 0 < auto.direct_tools < catalog.tools and 0 < auto.ptc_servers < len(SERVERS)
    assert auto.direct_schema_tokens <= AGGREGATE_DIRECT_TOKEN_BUDGET
    assert only.direct_tools == 0 and only.ptc_servers == len(SERVERS)


def test_a_ptc_server_never_signs_more_tools_than_it_lists_and_a_small_one_signs_them_all(
    report: OfflineReport,
) -> None:
    for catalog in report.catalogs:
        for volume in catalog.arms:
            assert volume.l2_signed <= volume.l2_listed <= catalog.tools
    only = _catalog(report, "one_server_20").arms[2]
    assert only.l2_listed == only.l2_signed == 20


@pytest.mark.parametrize(
    ("label", "tools"),
    [("one_server_160", 160), ("one_server_400", 400), ("one_server_600", 600), ("one_server_800", 800)],
)
def test_a_large_server_keeps_a_signature_for_every_tool_it_lists(
    report: OfflineReport, label: str, tools: int
) -> None:
    only = _catalog(report, label).arms[2]
    assert only.l2_listed == only.l2_signed == tools


def test_forcing_ptc_leaves_only_the_catalog_block_on_every_call(report: OfflineReport) -> None:
    for catalog in report.catalogs:
        only = catalog.arms[2]
        assert only.per_call_tokens == only.l1_tokens < catalog.arms[0].per_call_tokens


def test_the_ptc_servers_of_a_ten_server_catalog_name_every_tool(report: OfflineReport) -> None:
    for label, tools in (("ten_servers_100", 100), ("ten_servers_300", 300), ("ten_servers_800", 800)):
        only = _catalog(report, label).arms[2]
        assert only.l2_listed == tools


def test_search_finds_the_server_of_english_and_identifier_queries(report: OfflineReport) -> None:
    for label in ("ten_servers_100", "ten_servers_300", "ten_servers_800"):
        catalog = _catalog(report, label)
        rows = {row.kind: row for row in catalog.search if row.style == "all"}
        assert set(rows) == {"en", "zh", "zh_en", "ident"}
        for kind in ("en", "zh_en", "ident"):
            assert rows[kind].recall_at_1 >= 0.9, (label, kind)
            assert rows[kind].recall_at_5 >= 0.9, (label, kind)
        assert all(0 <= row.recall_at_1 <= row.recall_at_5 <= 1 for row in catalog.search)


def test_one_server_catalogs_have_nothing_to_search(report: OfflineReport) -> None:
    assert all(not catalog.search for catalog in report.catalogs if catalog.servers == 1)


def test_the_second_catalog_is_measured_beside_the_first(report: OfflineReport) -> None:
    held = report.heldout
    assert held.skills == 11
    assert 0 <= held.search.recall_at_1 <= held.search.recall_at_5 <= 1
    assert 0 <= held.false_hits <= held.negatives


def test_the_openapi_outcome_follows_the_budget(report: OfflineReport) -> None:
    openapi = report.openapi
    assert openapi.tools == openapi.operations
    assert openapi.direct_budget == AGGREGATE_DIRECT_TOKEN_BUDGET
    assert openapi.production_outcome == (
        "direct" if openapi.direct_schema_tokens <= openapi.direct_budget else "scripts"
    )


def test_hidden_parameter_coverage_is_a_share_of_each_fact_kind(report: OfflineReport) -> None:
    nested = report.nested
    assert set(nested.l2) == set(nested.l3) == set(nested.l2_small) == FACT_KINDS
    assert all(0.0 <= share <= 1.0 for share in (*nested.l2.values(), *nested.l3.values(), *nested.l2_small.values()))
    assert (
        nested.l3["top"] == nested.l2["top"] == nested.l2_small["top"] == 1.0
    )  # a top-level parameter is always visible
    assert all(
        nested.l3[kind] >= nested.l2[kind] for kind in FACT_KINDS
    )  # the tool's own document shows at least its listing
    assert (
        nested.l3["described"] > nested.l2["described"]
    )  # parameter descriptions are read only in the tool's own document


def test_the_floor_section_carries_its_budget_and_every_workload(report: OfflineReport) -> None:
    assert report.floor.call_budget == CALL_BUDGET
    assert len(report.floor.rows) == 8


def test_the_security_matrix_is_left_out_when_asked_to(report: OfflineReport) -> None:
    assert report.security is None


def test_the_text_report_has_every_section(report: OfflineReport) -> None:
    text = render_offline(report)
    for heading in (
        "prompt volume per arm",
        "search over the PTC servers",
        "OpenAPI:",
        "hidden parameters",
        "path floor",
        "security matrix: skipped",
    ):
        assert heading in text
