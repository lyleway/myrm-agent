# memory/

## Overview

Pluggable memory system for AI agents.

Agent-visible I/O implementations live strictly under ``agent_surface/`` (tools, MCP server, search policies, and recall formatting). Obsolete root facades have been completely removed.

Detailed design: [MEMORY_SYSTEM.md](MEMORY_SYSTEM.md)

Bug ledgers (local-only: git-ignored and excluded from the wheel): `memory_<start>_<end>_BUGFIX_LOG.md` in this directory, one file per 7-day window.

## File & Submodule Index

| File                     | Role     | Description                                                                                                   | I/O/P |
| ------------------------ | -------- | ------------------------------------------------------------------------------------------------------------- | ----- |
| __init__.py              | Package  | Facade that re-exports only the names production code imports; everything else is imported from its defining submodule. | —     |
| manager.py               | Core     | Public import path for ``MemoryManager`` and memory error types. | ✅    |
| setup.py                 | Core     | Out-of-the-box local memory factory. Combines SQLite and embedded Qdrant for zero-config persistence in standalone deployments. `_probe_embedding_dimension` returns the embedder's real size, or `0` when the probe fails — collections are then created by their first write (which sizes them from the vectors that write carries) instead of freezing a guessed size every later write would fail against. `embedding_config=None` assembles a sparse-authoritative manager (BM25 mirror is the store). The consolidation model is the explicit `consolidation_llm` when given and `dedup_llm` otherwise; consolidation, staleness review and recurrence checks share it. `open_local_graph_store` opens the claim graph (`graph.db` beside the memory stores): the factory attaches it to the manager it builds and any other process that deletes memories opens the same file, so a delete reaches the claims compiled from what it removes. | ✅    |
| types/                  | Core     | 记忆类型体系子包：`enums.py`（分类/层级/状态/冲突处置）、`base.py`（BaseMemory / Scope / Lifecycle / 证据与变更 DTO）、`records.py`（八类具体记忆模型）、`search.py`（检索结果与待审候选）；门面保持原导入面。详见 [types/_ARCH.md](types/_ARCH.md) | ✅    |
| config.py                | Core     | Memory configuration — functional switches and retrieval params only.                                         | ✅    |
| threshold_strategy.py    | Core     | Adaptive similarity-threshold strategies: the protocol and the library-size based default used by `RetrievalConfig`. | ✅    |
| _assistant_retrieval.py  | Internal | Two-Pass Assistant Retrieval for assistant-reference queries.                         | ✅    |
| adaptive.py              | Core     | Adaptive dual-channel selection logic. Analyzes query characteristics (token count,                           | ✅    |
| backup.py                | Core     | Provides BackupMetadata, BackupResult, RestoreResult.                                                         | ✅    |
| compression.py           | Core     | Transparent payload compression and external BLOB storage for ConversationMemory raw_exchange fields.         | ✅    |
| consolidation.py         | Core     | Hyper Consolidation Memory Block: 会话终态将工作记忆提取为 ProceduralMemory（自愈避坑规程，内置纯净性守卫过滤先验与未解决假说）与镜像为 EpisodicMemory 的 TaskDigest 资产并持久落盘。 | ✅    |
| domain_types.py          | Core     | Three-domain memory partitions (User, Assistant, Task) and 9 fine-grained categories with semantic classification heuristics. | ✅    |
| health.py                | Core     | Memory system diagnostics — instance-level health and maintenance reports.                                    | ✅    |
| intent_recognizers.py    | Core     | Query intent recognition and deterministic sub-graph router (5 query intents, ReDoS safety, zero-token cost). | ✅    |
| metrics.py               | Core     | Memory search quality metrics — lightweight, thread-safe counters.                                            | ✅    |
| observability.py         | Core     | Business-neutral memory operation, influence, retrieval trace (with typed stream warning codes), memory-space DTOs, and MemoryOperationSink protocol for app-layer dashboards and logs. | ✅    |
| query_analyzer.py        | Core     | Bilingual (EN/CN) query pattern recognition for person names, quoted phrases, preference queries, and assistant reference detection; the temporal marker and proximity anchor come from the same rules as the collect-stage window (`_internal/temporal_window.py`). Integrated into main retrieval path via search_service. | ✅    |
| query_sanitizer.py       | Core     | Agent Memory query preprocessing layer.                                                                       | ✅    |
| reliability.py           | Core     | Framework-safe memory reliability DTOs for probe results, repair plans, repair execution results, archive restore plans/results, import dry-run mappings, import plans (import source labels are business-owned and shape-validated, never vendor-enumerated), typed recall warning codes (MemoryGatherWarningCode), and recall benchmark summaries with IR metrics (ndcg, mrr, precision, latency percentiles). | ✅    |
| result_booster.py        | Core     | Result boosting for memory retrieval.                                                 | ✅    |
| security.py              | Core     | Public facade for memory security preflight scanning used by app-layer import and archive restore review flows. | ✅    |
| retriever.py             | Core     | RRF retriever for multi-source memory search with 3-tier deterministic tie-breaking (score descending -> hit_count descending -> id ascending) and white-box RecallDebugTrace (HitSource). rank(): geometric scoring (type-prior preservation & L1-normalized dynamic multipliers) → correction-chain suppression → hard cutoff → MMR → normalization. fuse(): RRF scoring → correction-chain suppression → MMR → deterministic normalization with hit attribution. Each pass reads the clock once and judges every candidate against that instant, so memories written milliseconds apart keep their order however long the scheduler takes between two candidates. | ✅    |
| retriever_scoring.py     | Core     | Per-candidate scoring mixed into `MemoryRetriever`: geometric signal fusion (recall counts are not a signal) plus keyword, temporal and pattern boosts, and the exact-fact hit test shared by both pipelines (a query names a stored identifier only when it writes it whole). The time signals (recency, gravity decay, temporal proximity) are measured to the `now` the pass passes in, and read the clock themselves only when called without one. | ✅    |
| session.py               | Core     | Conversation-level memory buffer. Buffers memory writes during a session and batch-flushes; refuses scan-blocked content when it is added (`MemoryTaintedError`); a buffered memory, rules included, records the session's chat, and a profile entry written through it names that chat | ✅    |
| session_post_process.py  | Core     | Unified post-session task runner (memory consolidation + proactive extraction). | ✅ |
| signals.py               | Core     | Context signals and per-type weight profiles for retrieval scoring: recency, importance, preference, rating, confidence and a fixed type prior. Recall counts are deliberately not a signal. Recency and gravity decay take the instant they measure age to (`now`), which defaults to the time of the call. | ✅    |
| text_utils.py            | Core     | Unified multi-language tokenization for memory retrieval. Uses re.UNICODE                                     | ✅    |

| Submodule   | Description                                                                       |
|-------------|-----------------------------------------------------------------------------------|
| `tool_guidance` | Tool memory procedural contract & deterministic synthesis subpackage.          |
| agent_surface/ | Agent-visible I/O: tools, MCP, recall sanitize SSOT, citations, corpus policy, wiki boundary. See [agent_surface/_ARCH.md](agent_surface/_ARCH.md). |
| _manager/  | Composable ``MemoryManager`` implementation modules.                               |
| _internal/ | Internal implementation details — not part of the public API.                     |
| conversation_search/ | Protocol-backed conversation recall (served via `memory_search_tool(corpus=sessions)`), source refs, scope/lineage DTOs, **expand_message_id window**, format `message_id`. |
| graph/      | Graph Store — async graph storage with SQLite CTE backend.                        |
| integration/ | Integration Memory — pulls data from third-party services into local memory for cross-source semantic retrieval. |
| protocols/  | Storage-agnostic protocols for the memory system.                                 |
| relational/ | Relational Store — abstract interface and SQLite implementation.                  |
| strategies/ | Optional memory strategies: forgetting, extraction, deduplication, consolidation, preference stability, recurrence-triggered consolidation, and staleness review. |
| proactive/ | Proactive follow-up track — LLM implicit commitment extraction and commitment record types; the host persists the records and delivers them on heartbeat. See [COMMITMENT_SYSTEM.md](proactive/COMMITMENT_SYSTEM.md). |
| profile_notes/ | Dual-Layer Profile & Working Notes Memory Budget & Garbage Purge Guard: deterministic intake noise filtering (task progress, ephemeral numbers, error traces), dual-layer routing (USER <= 1375c, MEMORY <= 2200c), and multi-tier capacity watermark governance. |
| onboarding/ | Onboarding insight sampling and first-encounter reporting for users migrating from other agent tools (sliding-window sampling, local redaction, fact distillation). See [onboarding/_ARCH.md](onboarding/_ARCH.md). |
| tool_guidance/ | Deterministic, cache-stable synthesis of procedural tool memory (traps) into bounded, zero-LLM tool guidance. See [tool_guidance/_ARCH.md](tool_guidance/_ARCH.md). |
| ephemeral/ | Subagent memory isolation: the read-only `ReadOnlyMemoryView` (reads delegate to the parent, writes raise `PermissionError`). See [ephemeral/_ARCH.md](ephemeral/_ARCH.md). |
| ephemeral_delta/ | In-memory, session-scoped transient buffer for prompt-cache-preserving deltas. See [ephemeral_delta/_ARCH.md](ephemeral_delta/_ARCH.md). |
| two_layer_dialectic/ | Dual-layer context injection engine preserving LLM Prompt Cache while resolving contradictions. See [two_layer_dialectic/_ARCH.md](two_layer_dialectic/_ARCH.md). |
| chunking/ | Conversation chunking strategies (exchange pair, user only, whole session, episodes) for verbatim storage, migration and extraction. See [chunking/_ARCH.md](chunking/_ARCH.md). |

## Key Dependencies

- `core`
- `infra`
- `utils`
