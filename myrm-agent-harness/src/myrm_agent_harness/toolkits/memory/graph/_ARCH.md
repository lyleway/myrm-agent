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
| sqlite_traversal.py | Core | Recursive CTE traversal, causal chain, cycle detection, and cascade deletion. | ✅ |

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

## Known limits

- The bi-temporal column step (`migrate_temporal_schema`) lists the columns and then adds each missing one with a plain `ALTER TABLE … ADD COLUMN`, so two stores that open the same graph database at the same moment, while it still lacks the temporal columns, can fail on `duplicate column name`. With two or four stores 53 of 60 trials had a store's first call fail; that store's next call succeeded and the file always ended complete (one store: 0 of 60; measured 2026-11-30). Only a database created before the temporal columns existed and not opened since is exposed, so the step was left as it is. Fold it into a tolerant add-column step when a first-call failure is seen in practice or another column step is added here.
