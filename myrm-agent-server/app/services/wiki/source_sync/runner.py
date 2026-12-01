"""Orchestrate wiki source sync runs.

[INPUT]
- app.services.wiki.source_sync.config_store (POS: per-agent wikiSourceSync UserConfig persistence)
- app.services.wiki.source_sync.state_store (POS: per-agent wikiSourceSyncState last-run observability)
- app.services.wiki.vault (POS: agent wiki vault path SSOT)
- app.services.wiki.source_sync.deferred_enqueue (POS: holds auto-compile enqueue until the duplicate scan has run)

[OUTPUT]
- run_wiki_source_sync: Feishu/Gmail/GDrive/RSS/Zotero orchestration + duplicate scan + optional compile enqueue + ingest SSE + persist scoped sync state

[POS]
Server SSOT for deterministic external-source pull into wiki raw/. Pull paths are zero-LLM;
compile enqueue requires a configured chat model when auto_compile is enabled, and happens only after the
post-run duplicate scan so identical documents are not compiled twice.
"""

from __future__ import annotations

import logging

from langchain_core.language_models import BaseChatModel
from myrm_agent_harness.toolkits.wiki import WikiStructure

from app.database.connection import get_session
from app.services.wiki.dedup_runner import run_post_sync_dedup_scan
from app.services.wiki.source_sync.config_store import load_wiki_source_sync_config
from app.services.wiki.source_sync.deferred_enqueue import DeferredCompileEnqueue
from app.services.wiki.source_sync.feishu import sync_feishu_docs_to_wiki
from app.services.wiki.source_sync.gdrive import sync_gdrive_folder_to_wiki
from app.services.wiki.source_sync.gmail import sync_gmail_label_to_wiki
from app.services.wiki.source_sync.rss import sync_rss_feeds_to_wiki
from app.services.wiki.source_sync.schemas import (
    WikiSourceSyncConfig,
    WikiSourceSyncRunSummary,
)
from app.services.wiki.source_sync.zotero import sync_zotero_library_to_wiki
from app.services.wiki.vault import resolve_wiki_vault_path

logger = logging.getLogger(__name__)


async def run_wiki_source_sync(
    *,
    llm: BaseChatModel | None,
    agent_id: str | None = None,
    config: WikiSourceSyncConfig | None = None,
) -> WikiSourceSyncRunSummary:
    async with get_session() as db:
        effective_config = config or await load_wiki_source_sync_config(db, agent_id=agent_id)

    structure = WikiStructure(resolve_wiki_vault_path(agent_id))
    deferred: DeferredCompileEnqueue | None = None
    archiver = None
    auto_compile = effective_config.auto_compile and llm is not None

    if llm is not None:
        from app.services.wiki.vault import get_wiki_archiver

        archiver = get_wiki_archiver(llm, agent_id=agent_id)
        structure = archiver._structure
        if auto_compile:
            deferred = DeferredCompileEnqueue(archiver._compiler, structure)
    elif effective_config.auto_compile:
        logger.warning("Wiki source sync: auto_compile requested but no LLM configured; raw-only mode")

    scan_completed = False
    try:
        run = await _pull_sources(
            structure,
            effective_config,
            auto_compile=auto_compile,
            compiler_enqueue=deferred,
        )
        if run.total_published > 0 or (deferred is not None and deferred.needs_scan):
            scan_completed = await run_post_sync_dedup_scan(agent_id=agent_id)
    finally:
        # Even a crashed pull must not strand files that were already written.
        if deferred is not None:
            await deferred.release(scan_completed=scan_completed)

    if run.total_published > 0 and archiver is not None:
        from app.services.wiki.ingest_events import publish_wiki_ingest_snapshot

        await publish_wiki_ingest_snapshot(archiver, agent_id=agent_id)

    logger.info(
        "Wiki source sync finished: published=%d skipped=%d failed=%d",
        run.total_published,
        run.total_skipped,
        run.total_failed,
    )

    try:
        from app.services.wiki.source_sync.state_store import (
            save_wiki_source_sync_state,
            state_from_run_summary,
        )

        async with get_session() as db:
            await save_wiki_source_sync_state(db, state_from_run_summary(run), agent_id=agent_id)
    except Exception as exc:
        logger.warning("Failed to persist wiki source sync state: %s", exc)

    return run


async def _pull_sources(
    structure: WikiStructure,
    effective_config: WikiSourceSyncConfig,
    *,
    auto_compile: bool,
    compiler_enqueue: DeferredCompileEnqueue | None,
) -> WikiSourceSyncRunSummary:
    max_items = effective_config.max_items_per_run
    run = WikiSourceSyncRunSummary()

    if effective_config.gmail_enabled:
        gmail_result = await sync_gmail_label_to_wiki(
            structure,
            label=effective_config.gmail_label,
            max_items=max_items,
            auto_compile=auto_compile,
            compiler_enqueue=compiler_enqueue,
        )
        run.results.append(gmail_result)

    if effective_config.rss_feeds:
        rss_result = await sync_rss_feeds_to_wiki(
            structure,
            feed_urls=effective_config.rss_feeds,
            max_items=max_items,
            auto_compile=auto_compile,
            compiler_enqueue=compiler_enqueue,
        )
        run.results.append(rss_result)

    if effective_config.gdrive_enabled:
        gdrive_result = await sync_gdrive_folder_to_wiki(
            structure,
            folder_id=effective_config.gdrive_folder_id,
            max_items=max_items,
            auto_compile=auto_compile,
            compiler_enqueue=compiler_enqueue,
        )
        run.results.append(gdrive_result)

    if effective_config.feishu_enabled:
        feishu_result = await sync_feishu_docs_to_wiki(
            structure,
            folder_token=effective_config.feishu_folder_token,
            max_items=max_items,
            auto_compile=auto_compile,
            compiler_enqueue=compiler_enqueue,
        )
        run.results.append(feishu_result)

    if effective_config.zotero_enabled:
        zotero_result = await sync_zotero_library_to_wiki(
            structure,
            api_key=effective_config.zotero_api_key,
            user_id=effective_config.zotero_user_id,
            max_items=max_items,
            auto_compile=auto_compile,
            compiler_enqueue=compiler_enqueue,
            base_url=effective_config.zotero_base_url,
        )
        run.results.append(zotero_result)

    run.total_published = sum(item.published for item in run.results)
    run.total_skipped = sum(item.skipped for item in run.results)
    run.total_failed = sum(item.failed for item in run.results)

    return run
