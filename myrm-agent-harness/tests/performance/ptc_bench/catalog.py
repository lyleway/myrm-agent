"""Deterministic tool catalogs, nested-schema sets and bilingual query sets of the PTC benchmark.

[INPUT]
- .vocabulary::SERVERS, ACTIONS, PLURAL_ACTIONS (POS: the words of the benchmark's API surface)

[OUTPUT]
- ToolSpec, Query, SchemaFact, NestedTool: the records the sections of the offline benchmark and the stub server share
- build_catalog(): the first N tools of a fixed 840-tool API surface (60 resources x 14 actions over 10 servers)
- build_queries(): English, raw Chinese, ``中文/english`` and identifier queries for every tool of a catalog
- build_nested_tools(): tools whose schemas hide parameters (nested objects, array items, enums, examples) behind unique tokens

[POS]
The workload of every offline measurement. It is generated, not recorded: it states a shape (ten servers, names in the
house style of their server, one or two sentences of description, a nested optional filter on lists) and makes no claim
to be the average API. Order is by action first so a small catalog still spans every server, and nothing is random, so
two runs of the benchmark read the same schemas, the same queries and the same gold answers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from tests.performance.ptc_bench.vocabulary import ACTIONS, PLURAL_ACTIONS, SERVERS, Resource, Style

type Schema = dict[str, object]
type QueryKind = Literal["en", "zh", "zh_en", "ident"]
type FactKind = Literal["top", "described", "deep", "shallow", "item", "enum", "example"]

QUERY_KINDS: tuple[QueryKind, ...] = ("en", "zh", "zh_en", "ident")


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One tool as its server exposes it."""

    name: str
    description: str
    input_schema: Schema
    server: str
    resource: Resource
    action: str
    style: Style


@dataclass(frozen=True, slots=True)
class Query:
    """What a caller types and the tool (and so the server) that answers it."""

    text: str
    kind: QueryKind
    gold_tool: str
    gold_server: str
    style: Style


@dataclass(frozen=True, slots=True)
class SchemaFact:
    """One thing a model needs to read to write a valid call, spelled as a token no other text contains."""

    kind: FactKind
    token: str


@dataclass(frozen=True, slots=True)
class NestedTool:
    tool: ToolSpec
    facts: tuple[SchemaFact, ...]


def object_schema(properties: dict[str, Schema], required: tuple[str, ...] = ()) -> Schema:
    schema: Schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    return schema


def _text() -> Schema:
    return {"type": "string"}


def _described(description: str) -> Schema:
    return {**_text(), "description": description}


def _id() -> Schema:
    return _described("Identifier of the target, as returned by the list call.")


def _status() -> Schema:
    return {**_text(), "enum": ["open", "active", "closed", "archived"], "description": "State to match."}


def _input_schema(action: str, resource: Resource) -> Schema:
    """The parameters of an action: a nested optional filter on lists, a patch or settings object on writes."""
    limit: Schema = {"type": "integer", "default": 20, "description": f"Maximum number of {resource.plural} to return."}
    note = {"note": _described("Free text recorded with the change.")}
    match action:
        case "list":
            filters = object_schema(
                {"status": _status(), "owner_id": _described("Only items of this owner.")},
            )
            filters["description"] = f"Narrow the {resource.plural} by state and owner."
            return object_schema(
                {
                    "query": _described(f"Words the {resource.singular} must contain."),
                    "limit": limit,
                    "cursor": _described("Page token from the previous call."),
                    "filter": filters,
                }
            )
        case "get":
            return object_schema({"id": _id()}, ("id",))
        case "delete" | "archive" | "restore" | "close" | "reopen" | "duplicate":
            return object_schema({"id": _id(), **note}, ("id",))
        case "create":
            settings = object_schema(
                {
                    "visibility": {"type": "string", "enum": ["private", "team", "public"]},
                    "notify": {"type": "boolean", "description": "Tell the watchers."},
                }
            )
            settings["description"] = "Initial settings."
            return object_schema(
                {
                    "name": _described(f"Display name of the {resource.singular}."),
                    "description": _described("Longer free text."),
                    "settings": settings,
                },
                ("name",),
            )
        case "update":
            patch = object_schema({"name": _text(), "description": _text(), "status": _status()})
            patch["description"] = "Only the fields to change."
            return object_schema({"id": _id(), "patch": patch}, ("id", "patch"))
        case "search":
            clause = object_schema(
                {"field": _described("Field to test."), "value": _described("Value to match.")},
            )
            return object_schema(
                {
                    "query": _described("Free text."),
                    "limit": limit,
                    "filters": {"type": "array", "description": "All clauses must hold.", "items": clause},
                },
                ("query",),
            )
        case "assign":
            return object_schema({"id": _id(), "assignee": _described("User or team identifier.")}, ("id", "assignee"))
        case "export":
            ids: Schema = {
                "type": "array",
                "items": _text(),
                "description": f"Identifiers of the {resource.plural} to export.",
            }
            return object_schema(
                {"ids": ids, "format": {"type": "string", "enum": ["csv", "json", "xlsx"]}},
                ("ids",),
            )
        case _:
            channel: Schema = {"type": "string", "enum": ["email", "push", "chat"], "description": "Where to notify."}
            return object_schema({"id": _id(), "channel": channel}, ("id",))


def _tool_name(action: str, noun: str, style: Style) -> str:
    words = [action, *noun.split()]
    if style == "snake":
        return "_".join(words)
    return words[0] + "".join(word.capitalize() for word in words[1:])


def _surface() -> list[ToolSpec]:
    """Every tool of the surface, action first and then server by server, so any prefix spans all servers."""
    tools: list[ToolSpec] = []
    for action, spec in ACTIONS.items():
        for server, (style, resources) in SERVERS.items():
            for resource in resources:
                sentence = spec.description.format(singular=resource.singular, plural=resource.plural)
                noun = resource.plural if action in PLURAL_ACTIONS else resource.singular
                tools.append(
                    ToolSpec(
                        name=_tool_name(action, noun, style),
                        description=f"{sentence} Part of the {server} service.",
                        input_schema=_input_schema(action, resource),
                        server=server,
                        resource=resource,
                        action=action,
                        style=style,
                    )
                )
    return tools


_SURFACE = _surface()
SURFACE_SIZE = len(_SURFACE)


def build_catalog(tools: int) -> list[ToolSpec]:
    """The first *tools* tools of the surface."""
    if not 0 < tools <= SURFACE_SIZE:
        raise ValueError(f"a catalog holds 1..{SURFACE_SIZE} tools, asked for {tools}")
    return _SURFACE[:tools]


def build_queries(catalog: Sequence[ToolSpec]) -> list[Query]:
    """Four queries for every tool of *catalog*: English, Chinese, ``中文/english``, the identifier."""
    queries: list[Query] = []
    for tool in catalog:
        spec = ACTIONS[tool.action]
        resource = tool.resource
        noun = resource.plural if tool.action in PLURAL_ACTIONS else resource.singular  # the number the tool name uses
        texts: dict[QueryKind, str] = {
            "en": spec.query.format(singular=resource.singular, plural=resource.plural),
            "zh": spec.zh_query.format(zh=resource.zh),
            "zh_en": f"{resource.zh}/{noun} {spec.zh_verb}/{tool.action}",
            "ident": tool.name,
        }
        queries.extend(Query(texts[kind], kind, tool.name, tool.server, tool.style) for kind in QUERY_KINDS)
    return queries


def _nested_tool(index: int, *, deep: bool) -> NestedTool:
    """One tool of the nested set. A deep schema (three levels) is flattened by the MCP pipeline; a shallow one stays nested."""
    p = f"{'zq' if deep else 'zr'}{index:03d}"
    group_names: tuple[str, ...]
    kind: FactKind
    if deep:
        group, group_names, kind = "buyer", ("name", "address", "street", "city"), "deep"
        group_schema = object_schema(
            {f"{p}name": _text(), f"{p}address": object_schema({f"{p}street": _text(), f"{p}city": _text()})}
        )
    else:
        group, group_names, kind = "filter", ("status", "owner"), "shallow"
        group_schema = object_schema({f"{p}status": _text(), f"{p}owner": _text()})
    lines: Schema = {"type": "array", "items": object_schema({f"{p}sku": _text(), f"{p}qty": {"type": "integer"}})}
    schema = object_schema(
        {
            f"{p}ref": _described(f"Reference {p}marker of the record."),
            f"{p}{group}": group_schema,
            f"{p}lines": lines,
            f"{p}mode": {**_text(), "enum": [f"{p}fast", f"{p}slow"]},
            f"{p}note": {**_text(), "nullable": True, "example": f"{p}hello"},
        },
        (f"{p}ref", f"{p}lines"),
    )
    names: dict[FactKind, tuple[str, ...]] = {
        "top": ("ref", group, "lines", "mode", "note"),
        "described": ("marker",),
        kind: group_names,
        "item": ("sku", "qty"),
        "enum": ("fast", "slow"),
        "example": ("hello",),
    }
    facts = tuple(SchemaFact(fact_kind, f"{p}{name}") for fact_kind, fact_names in names.items() for name in fact_names)
    tool = ToolSpec(
        name=f"{'submit' if deep else 'find'}_order_{index:03d}",
        description="Submit an order with a buyer, order lines and a delivery mode."
        if deep
        else "Find orders by a filter.",
        input_schema=schema,
        server="nested-set",
        resource=SERVERS["shop"][1][0],
        action="create" if deep else "list",
        style="snake",
    )
    return NestedTool(tool, facts)


def build_nested_tools(count: int = 40) -> list[NestedTool]:
    """*count* deep and *count* shallow tools whose every parameter, nested field, item property, enum member and example is a unique token."""
    return [_nested_tool(index, deep=deep) for deep in (True, False) for index in range(count)]
