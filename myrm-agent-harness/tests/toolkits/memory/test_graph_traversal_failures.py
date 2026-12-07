"""A traversal that cannot read the graph fails the way its callers expect, and says why in the log.

The causal chain is the one traversal whose callers handle a failure: it raises ``GraphQueryError``. The sibling
lookups and the two deletes answer "nothing found" or "nothing deleted", so a damaged graph store never fails a
memory search or a cleanup. A SQLite file without the graph tables stands in for the damaged store.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path

import aiosqlite
import pytest

from myrm_agent_harness.toolkits.memory.graph.exceptions import GraphQueryError
from myrm_agent_harness.toolkits.memory.graph.sqlite_traversal import (
    execute_causal_chain,
    execute_delete_all_by_owner,
    execute_delete_subgraph,
    execute_related_nodes,
    execute_related_nodes_with_depth,
)

TRAVERSAL_LOGGER = "myrm_agent_harness.toolkits.memory.graph.sqlite_traversal"


@pytest.fixture
async def tableless(tmp_path: Path) -> AsyncIterator[aiosqlite.Connection]:
    """A real SQLite connection with no graph tables: every statement against it fails."""
    async with aiosqlite.connect(tmp_path / "damaged.db") as conn:
        yield conn


async def test_the_causal_chain_raises_a_graph_query_error(tableless: aiosqlite.Connection) -> None:
    with pytest.raises(GraphQueryError, match="Causal chain query failed"):
        await execute_causal_chain(tableless, "M1")


async def test_related_nodes_answer_empty_and_log_why(
    tableless: aiosqlite.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=TRAVERSAL_LOGGER):
        assert await execute_related_nodes(tableless, "M1") == []

    assert "get_related_nodes failed" in caplog.text


async def test_related_nodes_with_depth_answer_empty_and_log_why(
    tableless: aiosqlite.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=TRAVERSAL_LOGGER):
        assert await execute_related_nodes_with_depth(tableless, "M1") == []

    assert "get_related_nodes_with_depth failed" in caplog.text


async def test_deleting_a_subgraph_deletes_nothing_and_logs_why(
    tableless: aiosqlite.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=TRAVERSAL_LOGGER):
        assert await execute_delete_subgraph(tableless, "M1") == 0

    assert "delete_subgraph failed for M1" in caplog.text


async def test_deleting_by_owner_deletes_nothing_and_logs_why(
    tableless: aiosqlite.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=TRAVERSAL_LOGGER):
        assert await execute_delete_all_by_owner(tableless, "u1") == 0

    assert "delete_all_by_owner failed for u1" in caplog.text
