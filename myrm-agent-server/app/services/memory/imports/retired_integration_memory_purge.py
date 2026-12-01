"""Remove the stores the retired integration-memory sync left behind.

[INPUT]
- app.core.retriever.vector.defaults::create_default_vector_store (POS: the embedded Qdrant store the memory system shares)
- app.config.settings::settings (POS: application configuration; the state directory)
- myrm_agent_harness.toolkits.context_bundle::ContextBundleFacade (POS: layout of the memory directory under the state directory)

[OUTPUT]
- RETIRED_VECTOR_COLLECTION / RETIRED_GRAPH_DB: names of the two stores the sync wrote
- purge_retired_integration_memory: drop the vector collection and the graph database files, return what was removed

[POS]
Startup data hygiene. Nothing reads or refreshes these stores any more, yet the collection keeps its
vectors on disk and in every volume snapshot. Wiki pages the sync mirrored into ``raw/integrations/`` are
knowledge-base content, possibly compiled together with the user's own sources, so they stay with the
wiki's own forget-source flow and are not touched here.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from myrm_agent_harness.toolkits.context_bundle import ContextBundleFacade

from app.config.settings import settings
from app.core.retriever.vector.defaults import create_default_vector_store

logger = logging.getLogger(__name__)

RETIRED_VECTOR_COLLECTION = "integration_memory"
RETIRED_GRAPH_DB = "integration_graph.db"


def _remove_graph_database_files(memory_path: Path) -> list[str]:
    """Delete the graph database and its journal side files; a missing directory holds nothing to delete."""
    removed: list[str] = []
    for path in sorted(memory_path.glob(f"{RETIRED_GRAPH_DB}*")):
        path.unlink(missing_ok=True)
        removed.append(path.name)
    return removed


async def purge_retired_integration_memory() -> list[str]:
    """Remove the retired sync's vector collection and graph database; return what was removed.

    Both removals are no-ops once the data is gone, so the call is idempotent and a deployment that
    never ran the sync touches nothing but the existence checks.
    """
    removed: list[str] = []

    store = await create_default_vector_store()
    if await store.delete_collection(RETIRED_VECTOR_COLLECTION):
        removed.append(f"vector collection {RETIRED_VECTOR_COLLECTION}")

    memory_path = ContextBundleFacade.from_state_dir(settings.database.state_dir, ensure_layout=False).memory_path()
    removed.extend(await asyncio.to_thread(_remove_graph_database_files, memory_path))

    if removed:
        logger.info("Removed retired integration memory data: %s", ", ".join(removed))
    return removed
