# graph/

## Overview
Graph Store — async graph storage with SQLite CTE backend.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Graph Store — async graph storage with SQLite CTE backend. | — |
| age_store.py | Core | Apache AGE Graph Store — enterprise-grade graph backend for SaaS deployments. | ✅ |
| base.py | Core | Graph store abstraction layer。Defines a backend-agnostic graph storage interface, data models (GraphNode, GraphRelationship, GraphQueryResult, GraphStats), and abstract methods including list_nodes/list_relationships/get_stats for visualization | ✅ |
| exceptions.py | Core | Graph store exceptions. | ✅ |
| sqlite_store.py | Core | Lightweight graph store backed by aiosqlite。Uses recursive CTE for graph queries, WAL mode, list_nodes/list_relationships/get_stats for visualization. The connection is opened through `open_hardened_async` under the connection lock and kept only once it is hardened and its tables exist, so a failed or cancelled open leaves nothing behind and the next call opens again; `close()` takes the same lock, so a close that overlaps an open waits for it | ✅ |
| sqlite_temporal.py | Core | SQLite bi-temporal schema, partial unique indexing (including the lineage lookups `source_memory_id`, `source_chat_id` and `latest_source_memory_id` that deleting memories and chats go through), point-in-time snapshot, and atomic supersession. | ✅ |
| sqlite_traversal.py | Core | Recursive CTE traversal, causal chain, cycle detection, and cascade deletion. The three traversal statements pin their join order in the SQL text (see Query plan contract). | ✅ |

## Key APIs

### supersede_relationship(old_rel_id, new_end_id, new_rel_type, new_properties, ...)
Atomically closes an existing relationship (setting `valid_until` and `superseded_by`) and inserts a new relationship (with `supersedes_id` back-pointer) in a single SQLite transaction.
- Returns: `tuple[GraphRelationship, GraphRelationship]` — `(old_superseded, new_active)`
- Guarded by partial unique index `WHERE valid_until IS NULL` to ensure single active edge per tuple without colliding with historical records.

### get_related_nodes_with_depth(node_id, rel_type, max_depth)
Multi-hop graph traversal returning sibling nodes with their hop depth.
- Returns: `list[tuple[str, int]]` — (node_id, depth) pairs
- depth=1: direct siblings, depth=2: indirect siblings
- Used by `enrich_with_graph()` with `asyncio.gather` for parallel traversal
- Sibling scoring uses unified formula: token overlap + distance decay + freshness + importance + channel affinity

### list_nodes(limit, offset, namespace)
Paginated listing of nodes with optional namespace pushdown filtering.
- Pushes `primary_namespace = ?` down to SQLite index for zero-cost agent isolation.

### list_relationships(limit, offset, rel_types, node_ids)
Paginated listing of relationships with induced subgraph pushdown.
- `node_ids`: When specified, filters edges strictly where `source_id IN (...) AND target_id IN (...)`. Short-circuits on empty list. Completely eliminates orphan islands anddegree miscounts in UI canvases.

## Query plan contract

The graph database never gathers planner statistics. With none (or all-zero or stale ones) SQLite can drive an edge scan with `idx_graph_rel_type`: every edge of the relation type, once per source row. The three traversal statements in `sqlite_traversal.py` (`RELATED_NODES_SQL`, `RELATED_NODES_WITH_DEPTH_SQL`, `causal_chain_query`) therefore pin their plan in the SQL text, and it does not depend on `sqlite_stat1`:

- `CROSS JOIN` makes SQLite keep the written join order, the anchored side first. The recursive step of the causal chain names the recursive table before the edge table, so each step looks its edges up by `source_id`.
- A unary plus on the self-join's `r2.rel_type` stops SQLite from using `idx_graph_rel_type` on the inner side, so each hop is an index lookup.
- Neither is redundant: with no or all-zero statistics (the usual state, since nothing gathers them), a plain `JOIN` or a missing plus sign brings the scan back. A new recursive query in this module pins its join order the same way.
- Do not run an unconditional `ANALYZE` when a graph database is opened: on a graph that is still empty it stores all-zero statistics, and with them an unpinned statement still scans every edge of the relation type per source row.
- `tests/toolkits/memory/test_graph_traversal_plans.py` holds the contract. With no, all-zero, stale and fresh statistics it reads `EXPLAIN QUERY PLAN` and fails when `idx_graph_rel_type` drives a statement or an edge table is scanned; a naive-join control must fail it, and random graphs with 15% of their edges closed (`valid_until` set) must return the same rows as the naive statements.

## Known limits

- The bi-temporal column step (`migrate_temporal_schema`) lists the columns and then adds each missing one with a plain `ALTER TABLE … ADD COLUMN`, so two stores that open the same graph database at the same moment, while it still lacks the temporal columns, can fail on `duplicate column name`. With two or four stores 53 of 60 trials had a store's first call fail; that store's next call succeeded and the file always ended complete (one store: 0 of 60; measured 2026-11-30). Only a database created before the temporal columns existed and not opened since is exposed, so the step was left as it is. Fold it into a tolerant add-column step when a first-call failure is seen in practice or another column step is added here.
- The answer-level retrieval evaluations ran on graph databases that were almost empty: of 54 evaluation `graph.db` files 49 held no node and no relationship, and 5 held 176 nodes and 8 relationships in total (read 2026-12-06). The effect of graph enrichment on answers is unmeasured, so those answer-level numbers are no evidence for it.
- The pinned plans were checked on synthetic graphs only (Zipf mention graphs, a 100,000-edge causal chain, randomized equivalence runs); the degree distribution of real graphs is unmeasured. Pinning removes the planner's dependence on statistics, not the cost of expanding many siblings: on an extreme Zipf graph (10,000 memories, 2,000 entities, 24,328 edges, 6,798 to 9,786 siblings per hit) one expansion took p50 7.8 s and p90 12.9 s, past the 10-second retrieval budget at p90 (measured 2026-12-06).
