"""Graph traversals keep an index-lookup plan without planner statistics, and return what a naive join returns.

The graph never gathers statistics, so SQLite plans from none, from all-zero ones (``ANALYZE`` on a graph that
was still empty) or from stale ones (``ANALYZE`` on a small graph that later grew). In each state the three
traversals must reach edges by index lookup instead of scanning a relation type once per source row. Timing is
not asserted; the plan is the contract, and the naive-join text below is the oracle for the returned rows.
"""

from __future__ import annotations

import random
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Literal

import aiosqlite
import pytest

from myrm_agent_harness.toolkits.memory.graph.sqlite_temporal import migrate_temporal_schema
from myrm_agent_harness.toolkits.memory.graph.sqlite_traversal import (
    RELATED_NODES_SQL,
    RELATED_NODES_WITH_DEPTH_SQL,
    causal_chain_query,
)

StatsState = Literal["none", "zero", "stale", "fresh"]
SqlParam = str | int
Statement = tuple[str, list[SqlParam]]

NAIVE_RELATED_SQL = """
    SELECT DISTINCT r2.source_id
    FROM graph_relationships r1
    JOIN graph_relationships r2 ON r1.target_id = r2.target_id
    WHERE r1.source_id = ? AND r1.rel_type = ? AND r1.valid_until IS NULL
      AND r2.rel_type = ? AND r2.source_id != ? AND r2.valid_until IS NULL
"""

NAIVE_RELATED_WITH_DEPTH_SQL = """
    WITH RECURSIVE related AS (
        SELECT DISTINCT r2.source_id AS node_id, 1 AS depth, ',' || r2.source_id || ',' AS path
        FROM graph_relationships r1
        JOIN graph_relationships r2 ON r1.target_id = r2.target_id
        WHERE r1.source_id = ? AND r1.rel_type = ? AND r1.valid_until IS NULL
          AND r2.rel_type = ? AND r2.source_id != ? AND r2.valid_until IS NULL

        UNION ALL

        SELECT DISTINCT r2.source_id AS node_id, rd.depth + 1 AS depth, rd.path || r2.source_id || ',' AS path
        FROM related rd
        JOIN graph_relationships r1 ON r1.source_id = rd.node_id
        JOIN graph_relationships r2 ON r1.target_id = r2.target_id
        WHERE r1.rel_type = ? AND r1.valid_until IS NULL
          AND r2.rel_type = ? AND r2.source_id != ? AND r2.valid_until IS NULL
          AND instr(rd.path, ',' || r2.source_id || ',') = 0
          AND rd.depth < ?
    )
    SELECT node_id, MIN(depth) AS depth FROM related GROUP BY node_id ORDER BY depth
"""

NAIVE_CAUSAL_CHAIN_SQL = """
    WITH RECURSIVE causal_chain AS (
        SELECT source_id, target_id, rel_type, 1 as depth, ',' || source_id || ',' || target_id || ',' as path
        FROM graph_relationships
        WHERE source_id = ? AND valid_until IS NULL AND (rel_type = ?)

        UNION ALL

        SELECT r.source_id, r.target_id, r.rel_type, c.depth + 1, c.path || r.target_id || ','
        FROM graph_relationships r
        INNER JOIN causal_chain c ON r.source_id = c.target_id
        WHERE c.depth < ? AND r.valid_until IS NULL AND (r.rel_type = ?)
          AND instr(c.path, ',' || r.target_id || ',') = 0
    )
    SELECT DISTINCT target_id, depth FROM causal_chain ORDER BY depth
"""

EDGE_TABLE_ALIASES = ("r1", "r2", "r", "graph_relationships")


async def insert_graph(
    conn: aiosqlite.Connection, *, memories: int, entities: int, seed: int, prefix: str, expired_share: float = 0.0
) -> None:
    """Memories mention entities with a Zipf-like skew (a few hub entities) and chain to each other with ``causes``."""
    rng = random.Random(seed)
    weights = [1.0 / (rank + 1) for rank in range(entities)]
    memory_ids = [f"{prefix}M{i}" for i in range(memories)]
    entity_ids = [f"{prefix}E{i}" for i in range(entities)]
    await conn.executemany(
        "INSERT INTO graph_nodes (id, labels, properties) VALUES (?, '[]', '{}')",
        [(i,) for i in memory_ids + entity_ids],
    )
    edges: set[tuple[str, str, str]] = set()
    for memory_id in memory_ids:
        for entity in rng.choices(entity_ids, weights=weights, k=rng.randint(1, 4)):
            edges.add((memory_id, entity, "MENTIONS"))
        for other in rng.sample(memory_ids, k=min(2, len(memory_ids))):
            if other != memory_id:
                edges.add((memory_id, other, rng.choice(("causes", "RELATED_TO"))))
    rows = [
        (f"{prefix}r{n}", s, t, rel, "2020-01-01" if rng.random() < expired_share else None)
        for n, (s, t, rel) in enumerate(sorted(edges))
    ]
    await conn.executemany(
        "INSERT INTO graph_relationships (id, source_id, target_id, rel_type, valid_until) VALUES (?, ?, ?, ?, ?)", rows
    )
    await conn.commit()


async def open_graph(
    path: Path, state: StatsState, *, seed: int = 7, expired_share: float = 0.0
) -> aiosqlite.Connection:
    conn = await aiosqlite.connect(path)
    await migrate_temporal_schema(conn)
    if state == "zero":
        await conn.execute("ANALYZE")
    elif state == "stale":
        await insert_graph(conn, memories=8, entities=4, seed=1, prefix="old", expired_share=0.0)
        await conn.execute("ANALYZE")
    await insert_graph(conn, memories=150, entities=40, seed=seed, prefix="", expired_share=expired_share)
    if state == "fresh":
        await conn.execute("ANALYZE")
    return conn


@pytest.fixture(params=["none", "zero", "stale", "fresh"])
async def graph(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[aiosqlite.Connection]:
    conn = await open_graph(tmp_path / "graph.db", request.param)
    yield conn
    await conn.close()


def statements(node: str, *, naive: bool) -> dict[str, Statement]:
    causal_sql, causal_params = causal_chain_query(node, 5, ["causes"])
    return {
        "related": (
            NAIVE_RELATED_SQL if naive else RELATED_NODES_SQL,
            [node, "MENTIONS", "MENTIONS", node],
        ),
        "related_with_depth": (
            NAIVE_RELATED_WITH_DEPTH_SQL if naive else RELATED_NODES_WITH_DEPTH_SQL,
            [node, "MENTIONS", "MENTIONS", node, "MENTIONS", "MENTIONS", node, 2],
        ),
        "causal_chain": (
            NAIVE_CAUSAL_CHAIN_SQL if naive else causal_sql,
            [node, "causes", 5, "causes"] if naive else causal_params,
        ),
    }


async def plan_lines(conn: aiosqlite.Connection, statement: Statement) -> list[str]:
    sql, params = statement
    async with conn.execute("EXPLAIN QUERY PLAN " + sql, params) as cursor:
        return [str(row[3]) for row in await cursor.fetchall()]


def lookup_violations(plan: Sequence[str]) -> list[str]:
    """Plan rows that scan edges or drive them by relation type; scanning a CTE row set is fine."""
    return [
        line
        for line in plan
        if "idx_graph_rel_type" in line or (line.startswith("SCAN ") and line.split()[1] in EDGE_TABLE_ALIASES)
    ]


async def test_traversals_look_edges_up_by_index_in_every_statistics_state(graph: aiosqlite.Connection) -> None:
    for name, statement in statements("M3", naive=False).items():
        plan = await plan_lines(graph, statement)
        assert lookup_violations(plan) == [], f"{name}: {plan}"


async def test_the_plan_check_flags_the_naive_join_text_without_statistics(tmp_path: Path) -> None:
    conn = await open_graph(tmp_path / "graph.db", "none")
    try:
        for name, statement in statements("M3", naive=True).items():
            assert lookup_violations(await plan_lines(conn, statement)) != [], name
    finally:
        await conn.close()


@pytest.mark.parametrize("seed", [1, 2, 3])
async def test_traversals_return_what_the_naive_join_returns(tmp_path: Path, seed: int) -> None:
    conn = await open_graph(tmp_path / f"graph{seed}.db", "fresh", seed=seed, expired_share=0.15)
    try:
        for index in range(0, 150, 5):
            node = f"M{index}"
            naive, optimized = statements(node, naive=True), statements(node, naive=False)
            for name in naive:
                async with conn.execute(*naive[name]) as cursor:
                    expected = sorted(await cursor.fetchall())
                async with conn.execute(*optimized[name]) as cursor:
                    assert sorted(await cursor.fetchall()) == expected, f"{name} from {node}"
    finally:
        await conn.close()


async def test_causal_chain_follows_every_relation_when_no_type_is_given(tmp_path: Path) -> None:
    conn = await open_graph(tmp_path / "graph.db", "none", seed=5)
    try:
        sql, params = causal_chain_query("M3", 3, [])
        async with conn.execute(sql, params) as cursor:
            reached = {row[0] for row in await cursor.fetchall()}
        async with conn.execute(
            "SELECT target_id FROM graph_relationships WHERE source_id = 'M3' AND valid_until IS NULL"
        ) as cursor:
            direct = {row[0] for row in await cursor.fetchall()}
        assert direct <= reached
    finally:
        await conn.close()
