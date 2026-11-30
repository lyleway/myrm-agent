"""The ref table grows per document and is never replaced by a later, narrower snapshot."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.browser.session.ref_table import RefTable, ref_order
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo, RefReach


def _info(role: str = "button", name: str = "") -> RefInfo:
    return RefInfo(role=role, name=name)


def _merge(
    table: RefTable,
    refs: dict[str, RefInfo],
    *,
    blocked: dict[str, RefInfo] | None = None,
    document: str = "doc-1",
    reach: RefReach | None = None,
    url: str = "https://example.test/",
) -> None:
    table.merge(refs, blocked=blocked or {}, document=document, reach=reach, url=url)


class TestGrowth:
    def test_a_scoped_snapshot_adds_to_the_table_without_dropping_the_rest(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info(name="A"), "e2": _info(name="B")})

        _merge(table, {"e2": _info(name="B")})

        assert set(table.view()) == {"e1", "e2"}

    def test_the_latest_snapshot_wins_for_a_ref_it_repeats(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info(name="Old")})

        _merge(table, {"e1": _info(name="New")})

        assert table.get("e1") == _info(name="New")

    def test_a_new_document_starts_the_table_over(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info()}, document="doc-1")

        _merge(table, {"e7": _info()}, document="doc-2")

        assert set(table.view()) == {"e7"}

    def test_the_same_document_keeps_refs_of_elements_that_have_since_gone(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info(), "e2": _info()})

        _merge(table, {"e2": _info()})

        assert "e1" in table

    def test_the_url_of_the_latest_snapshot_is_remembered(self) -> None:
        table = RefTable(last_snapshot_url="https://a.test/")

        _merge(table, {}, url="https://b.test/page")

        assert table.last_snapshot_url == "https://b.test/page"


class TestBlocked:
    def test_a_blocked_ref_is_known_as_blocked_and_is_not_addressable(self) -> None:
        table = RefTable()

        _merge(table, {"e1": _info()}, blocked={"e2": _info(name="Menu")})

        assert table.blocked("e2") == _info(name="Menu")
        assert "e2" not in table
        assert table.get("e2") is None

    def test_a_ref_that_becomes_blocked_leaves_the_table(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info(), "e2": _info()})

        _merge(table, {}, blocked={"e2": _info()})

        assert "e2" not in table
        assert "e1" in table

    def test_the_next_snapshot_decides_what_is_blocked_now(self) -> None:
        table = RefTable()
        _merge(table, {}, blocked={"e2": _info()})

        _merge(table, {"e2": _info()})

        assert table.blocked("e2") is None
        assert "e2" in table

    def test_an_action_clears_what_was_blocked(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info()}, blocked={"e2": _info()})

        table.clear_blocked()

        assert table.blocked("e2") is None
        assert "e1" in table


class TestResolvability:
    """The browser resolves a ref against its latest snapshot only; the table says which refs need a whole-page capture."""

    def test_a_whole_page_snapshot_leaves_every_ref_resolvable(self) -> None:
        table = RefTable()

        _merge(table, {"e1": _info(), "f1e2": _info()}, reach=None)

        assert not table.needs_page_snapshot("e1")
        assert not table.needs_page_snapshot("e7")

    def test_a_ref_a_narrower_snapshot_left_out_needs_a_whole_page_capture(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info(), "e2": _info()})

        _merge(table, {"e2": _info()}, reach=RefReach(frozenset({"e2"}), top_frame=0))

        assert table.needs_page_snapshot("e1")
        assert not table.needs_page_snapshot("e2")

    def test_a_top_frame_that_carries_a_prefix_is_restored_like_one_that_does_not(self) -> None:
        """From its second page on, a tab's top frame numbers its refs ``f4e1``; an iframe next to it stays out."""
        table = RefTable()
        refs = {"f4e1": _info(), "f4e2": _info(), "f5e2": _info()}

        _merge(table, refs, reach=RefReach(frozenset({"f4e2"}), top_frame=4))

        assert table.needs_page_snapshot("f4e1")
        assert not table.needs_page_snapshot("f4e2")
        assert not table.needs_page_snapshot("f5e2")

    def test_a_ref_of_an_iframe_is_never_restored_that_way(self) -> None:
        table = RefTable()

        _merge(table, {"e2": _info(), "f1e3": _info()}, reach=RefReach(frozenset({"e2"}), top_frame=0))

        assert not table.needs_page_snapshot("f1e3")

    @pytest.mark.parametrize(
        ("ref", "top_frame"),
        [("e1", None), ("weird", 0), ("e1x", 0)],
        ids=["unknown top frame", "ref of another shape", "trailing text"],
    )
    def test_nothing_is_restored_without_a_known_frame_of_the_ref(self, ref: str, top_frame: int | None) -> None:
        table = RefTable()

        _merge(table, {ref: _info()}, reach=RefReach(frozenset({"e9"}), top_frame=top_frame))

        assert not table.needs_page_snapshot(ref)

    def test_a_whole_page_capture_makes_every_ref_resolvable_again(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info(), "e2": _info()}, reach=RefReach(frozenset({"e2"}), top_frame=0))

        table.page_captured()

        assert not table.needs_page_snapshot("e1")

    def test_the_next_snapshot_decides_again(self) -> None:
        table = RefTable()
        _merge(table, {"e1": _info(), "e2": _info()}, reach=RefReach(frozenset({"e2"}), top_frame=0))
        table.page_captured()

        _merge(table, {"e1": _info()}, reach=RefReach(frozenset({"e1"}), top_frame=0))

        assert table.needs_page_snapshot("e2")


class TestReading:
    def test_the_range_orders_refs_by_number_not_by_text(self) -> None:
        table = RefTable()

        _merge(table, {"e10": _info(), "e2": _info(), "e9": _info()})

        assert table.ref_range() == "e2-e10"

    def test_a_ref_inside_an_iframe_sorts_after_the_refs_of_the_main_frame(self) -> None:
        table = RefTable()

        _merge(table, {"f2e1": _info(), "e500": _info(), "f1e30": _info()})

        assert table.ref_range() == "e500-f2e1"

    def test_an_empty_table_has_no_range(self) -> None:
        assert RefTable().ref_range() == "none"

    def test_the_view_cannot_be_written_and_follows_the_table(self) -> None:
        table = RefTable()
        view = table.view()

        _merge(table, {"e1": _info()})

        assert "e1" in view
        with pytest.raises(TypeError):
            view["e2"] = _info()  # type: ignore[index]

    def test_items_and_length_describe_the_addressable_refs(self) -> None:
        table = RefTable()

        _merge(table, {"e1": _info(name="A")}, blocked={"e2": _info()})

        assert dict(table.items()) == {"e1": _info(name="A")}
        assert len(table) == 1


@pytest.mark.parametrize(
    ("refs", "ordered"),
    [
        (["e3", "e1", "e2"], ["e1", "e2", "e3"]),
        (["f1e2", "e9", "f1e1"], ["e9", "f1e1", "f1e2"]),
        (["odd", "e1"], ["e1", "odd"]),
    ],
)
def test_ref_order(refs: list[str], ordered: list[str]) -> None:
    assert sorted(refs, key=ref_order) == ordered
