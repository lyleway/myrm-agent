"""How a SKILL.md body is read: which tools it lists and which it shows with their parameters."""

from __future__ import annotations

from tests.performance.ptc_bench.volumes import listed_and_signed

BODY = """# Orders Skill

## Functions

- get_order(*, id:string) — Get an order.
- list_orders — names only
- create_order() — takes nothing
- cancel_order_now(*, id:string) — Cancel.

## Calling

Use get_order and list_orders from the examples. `delete_order(*, id)` is not listed here.
"""


def test_a_tool_shown_with_a_parameter_list_is_listed_and_signed() -> None:
    assert listed_and_signed(BODY, ["get_order"]) == (1, 1)


def test_a_tool_named_without_parameters_is_listed_but_not_signed() -> None:
    assert listed_and_signed(BODY, ["list_orders"]) == (1, 0)


def test_a_tool_with_an_empty_parameter_list_is_signed() -> None:
    assert listed_and_signed(BODY, ["create_order"]) == (1, 1)


def test_a_mention_in_the_prose_or_in_code_is_not_a_listing() -> None:
    assert listed_and_signed(BODY, ["delete_order"]) == (0, 0)


def test_a_name_that_only_starts_another_tool_is_not_that_tool() -> None:
    assert listed_and_signed(BODY, ["cancel_order"]) == (0, 0)
    assert listed_and_signed(BODY, ["list_order"]) == (0, 0)


def test_counts_add_up_over_the_tools_asked_for() -> None:
    names = ["get_order", "list_orders", "create_order", "cancel_order_now", "delete_order"]
    assert listed_and_signed(BODY, names) == (4, 3)


def test_a_name_with_regex_characters_is_matched_literally() -> None:
    assert listed_and_signed("- aXb(*, x:string) — another tool\n", ["a.b"]) == (0, 0)
    assert listed_and_signed("- a.b(*, x:string) — the tool\n", ["a.b"]) == (1, 1)
