"""MemoryManager mixin module (internal). Do not import directly."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.memory._internal.bm25_sparse import wrap_with_bm25_sparse_index
from myrm_agent_harness.toolkits.memory._manager.host import MemoryManagerHost
from myrm_agent_harness.toolkits.memory._manager.shared import (
    AgentMemoryPolicy,
    EmbeddingCacheProtocol,
    EmbeddingProtocol,
    GovernanceService,
    GraphStoreProtocol,
    MaintenanceService,
    MemoryConfig,
    MemoryError,
    MemoryRetrievalTrace,
    MemoryRetriever,
    MemoryScope,
    MemorySearchService,
    MemoryType,
    MemoryWriter,
    PreferenceStabilityStrategy,
    RecallMode,
    RecurrenceDetector,
    RelationalStoreProtocol,
    VectorStoreProtocol,
    _log_background_task_failure,
    build_episodic_deduplicator,
    build_scope,
    build_semantic_deduplicator,
    derive_namespaces,
    logger,
)

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

    from myrm_agent_harness.toolkits.memory._internal.search_service.base import FTS5SearcherFunc
    from myrm_agent_harness.toolkits.memory.strategies.consolidation import (
        ConflictCallback,
        ConsolidationCompleteCallback,
    )
    from myrm_agent_harness.toolkits.memory.strategies.preference_stability_store import PreferenceFacetStoreProtocol


class MemoryManagerCore(MemoryManagerHost):
    """Orchestrates all memory operations. Bound to a single user via ``user_id``.

    ``all_scopes=True`` makes the manager own every namespace of that user: deletion, metadata lookups and rule
    lookups then reach memories written under any agent, channel or project scope. A chat-deletion cascade needs
    this because it cannot know which scope wrote a memory.
    """

    __slots__ = (
        "_active_session",
        "_all_scopes",
        "_approval_required",
        "_cache",
        "_config",
        "_consolidation_llm",
        "_deduplicator",
        "_embedding",
        "_fts5_searcher",
        "_governance",
        "_graph",
        "_last_cited_memory_ids",
        "_maintenance_lock",
        "_maintenance_service",
        "_memory_policy",
        "_namespaces",
        "_on_conflict",
        "_on_consolidation_complete",
        "_preference_strategy",
        "_recall_mode",
        "_recurrence_detector",
        "_relational",
        "_retriever",
        "_scope",
        "_search_service",
        "_session_count",
        "_sparse_authoritative",
        "_stores_since_consolidation",
        "_user_id",
        "_vector",
        "_writer",
    )

    def __init__(
        self,
        config: MemoryConfig,
        user_id: str,
        relational: RelationalStoreProtocol | None = None,
        vector: VectorStoreProtocol | None = None,
        graph: GraphStoreProtocol | None = None,
        embedding: EmbeddingProtocol | None = None,
        cache: EmbeddingCacheProtocol | None = None,
        approval_required: bool = False,
        sparse_authoritative: bool = False,
        dedup_llm: BaseChatModel | None = None,
        consolidation_llm: BaseChatModel | None = None,
        fts5_searcher: FTS5SearcherFunc | None = None,
        auto_warmup: bool = True,
        namespaces: list[str] | None = None,
        agent_id: str | None = None,
        channel_id: str | None = None,
        conversation_id: str | None = None,
        task_id: str | None = None,
        memory_policy: AgentMemoryPolicy | None = None,
        recall_mode: RecallMode = RecallMode.HYBRID,
        preference_facet_store: PreferenceFacetStoreProtocol | None = None,
        on_conflict: ConflictCallback | None = None,
        on_consolidation_complete: ConsolidationCompleteCallback | None = None,
        all_scopes: bool = False,
    ) -> None:
        self._user_id = user_id
        self._all_scopes = all_scopes
        self._recall_mode = recall_mode
        self._memory_policy = memory_policy
        self._on_conflict = on_conflict
        self._on_consolidation_complete = on_consolidation_complete
        self._namespaces = derive_namespaces(
            namespaces=namespaces,
            agent_id=agent_id,
            channel_id=channel_id,
            conversation_id=conversation_id,
            task_id=task_id,
            memory_policy=memory_policy,
        )
        self._scope = build_scope(
            namespaces=self._namespaces,
            agent_id=agent_id,
            channel_id=channel_id,
            conversation_id=conversation_id,
            task_id=task_id,
            memory_policy=memory_policy,
        )
        self._config = config
        self._relational = relational
        # Wrap once at the single vector assignment so every consumer (writer,
        # search service, maintenance, recurrence) shares the same BM25 sparse
        # mirror; the wrapper is a pure pass-through until the index warms up.
        # ``sparse_authoritative`` is an explicit deployment decision (see
        # create_local_memory_manager), not "no embedding": a metadata-only
        # manager can hold dense collections without an embedding backend.
        self._sparse_authoritative = sparse_authoritative
        self._vector = wrap_with_bm25_sparse_index(vector, sparse_authoritative=sparse_authoritative)
        self._graph = graph
        self._embedding = embedding
        self._cache = cache
        if approval_required and relational is None:
            raise MemoryError("approval_required=True requires a relational backend")
        self._approval_required = approval_required
        self._retriever = MemoryRetriever(config.retrieval)
        self._active_session = None
        self._session_count = 0
        self._stores_since_consolidation = 0
        self._last_cited_memory_ids = []
        self._deduplicator = self._init_deduplicator(dedup_llm) if dedup_llm else None
        self._writer = MemoryWriter(
            config=config,
            user_id=self._user_id,
            scope=self._scope,
            namespaces=self._namespaces,
            approval_required=approval_required,
            bind_scope_func=self._bind_scope,
            submit_pending_func=self.submit_pending,
            store_semantic_func=self._store_semantic,
            store_episodic_func=self._store_episodic,
            store_procedural_func=self._store_procedural,
            store_semantics_batch_func=self._store_semantics_batch,
            store_episodics_batch_func=self._store_episodics_batch,
            store_procedurals_batch_func=self._store_procedurals_batch,
            store_conversations_batch_func=self._store_conversations_batch,
            deduplicate_semantic_batch_func=build_semantic_deduplicator(
                vector=self._vector,
                embedding=embedding,
                config=config,
                cache=cache,
                deduplicator=self._deduplicator,
            ),
            deduplicate_episodic_batch_func=build_episodic_deduplicator(
                vector=self._vector,
                embedding=embedding,
                config=config,
                cache=cache,
                deduplicator=self._deduplicator,
            ),
        )
        if fts5_searcher is None and relational is not None:
            fts5_searcher = relational.search_fts5

        self._search_service = MemorySearchService(
            namespaces=self._namespaces,
            current_channel_id=self._scope.channel_id,
            config=config,
            vector=self._vector,
            graph=graph,
            relational=relational,
            embedding=embedding,
            cache=cache,
            retriever=self._retriever,
            fts5_searcher=fts5_searcher,
        )
        self._governance = GovernanceService(
            user_id=self._user_id,
            config=config,
            relational=relational,
            namespaces=self._namespaces,
            scope=self._scope,
        )
        self._maintenance_service = MaintenanceService(
            config=config,
            vector=self._vector,
            graph=graph,
            relational=relational,
            namespaces=self._namespaces,
        )
        self._consolidation_llm = consolidation_llm
        self._fts5_searcher: FTS5SearcherFunc | None = fts5_searcher
        self._maintenance_lock = asyncio.Lock()
        self._preference_strategy = (
            PreferenceStabilityStrategy(preference_facet_store) if preference_facet_store is not None else None
        )
        self._recurrence_detector = (
            self._init_recurrence_detector(
                config,
                self._vector,
                embedding,
                user_id=self._user_id,
                primary_namespace=self._scope.primary_namespace,
            )
            if config.recurrence.enabled and self._vector is not None and embedding is not None
            else None
        )

        if (
            auto_warmup
            and config.dedup.warmup_cache
            and cache is not None
            and vector is not None
            and embedding is not None
        ):
            task = asyncio.create_task(self._warmup_embedding_cache())
            task.add_done_callback(_log_background_task_failure)

    def _init_deduplicator(self, llm: BaseChatModel) -> object | None:
        try:
            from myrm_agent_harness.toolkits.memory.strategies.deduplicator import (
                SmartDeduplicator,
            )

            dedup_params = self._config.dedup
            return SmartDeduplicator(
                llm,
                high_threshold=dedup_params.high_threshold,
                low_threshold=dedup_params.low_threshold,
                time_window_hours=dedup_params.time_window_hours,
                max_cache_size=dedup_params.hash_cache_capacity,
                normalization_level=int(dedup_params.normalization_level),
                adaptive_capacity=dedup_params.adaptive_capacity,
                capacity_multiplier=dedup_params.capacity_multiplier,
                persist_hash_cache=dedup_params.persist_hash_cache,
                hash_cache_path=dedup_params.hash_cache_path,
            )
        except Exception as e:
            logger.warning("Failed to initialize deduplicator: %s", e)
            return None

    @staticmethod
    def _init_recurrence_detector(
        config: MemoryConfig,
        vector: VectorStoreProtocol,
        embedding: EmbeddingProtocol,
        *,
        user_id: str,
        primary_namespace: str,
    ) -> RecurrenceDetector:
        """Initialize recurrence detector with config params.

        ``vector`` is the manager's wrapped store, so the detector shares the BM25 sparse mirror. The detector reads
        only the buffer rows of this manager's user and write scope.
        """
        rc = config.recurrence
        return RecurrenceDetector(
            embedding=embedding,
            vector=vector,
            collection_prefix=config.collection_prefix,
            user_id=user_id,
            primary_namespace=primary_namespace,
            similarity_threshold=rc.similarity_threshold,
            recurrence_k=rc.recurrence_k,
            buffer_capacity=rc.buffer_capacity,
            importance_preemption=rc.importance_preemption,
        )

    @property
    def user_id(self) -> str:
        return self._user_id

    @property
    def namespaces(self) -> list[str]:
        return self._namespaces

    @property
    def scope(self) -> MemoryScope:
        return self._scope.model_copy(deep=True)

    @property
    def memory_policy(self) -> AgentMemoryPolicy | None:
        return self._memory_policy

    @property
    def config(self) -> MemoryConfig:
        return self._config

    @property
    def recall_mode(self) -> RecallMode:
        return self._recall_mode

    @property
    def last_cited_memory_ids(self) -> list[str]:
        """Memory IDs cited in the most recent memory_recall tool call."""
        return self._last_cited_memory_ids

    @property
    def last_retrieval_trace(self) -> MemoryRetrievalTrace | None:
        """Retrieval trace from the most recent search call."""
        return self._search_service.last_trace

    def set_last_cited_memory_ids(self, ids: list[str]) -> None:
        """Record cited memory IDs from the latest memory_recall result."""
        self._last_cited_memory_ids = ids

    @property
    def has_relational(self) -> bool:
        return self._relational is not None

    @property
    def has_vector(self) -> bool:
        return self._vector is not None and self._embedding is not None

    @property
    def has_vector_store(self) -> bool:
        """Whether a vector backend backs this manager's memories.

        Distinct from ``has_vector`` (dense capability): without an embedding
        backend the BM25 sparse mirror is still a vector store, so semantic and
        episodic memories are writable, countable and deletable.
        """
        return self._vector is not None

    @property
    def vector_is_persistent(self) -> bool:
        """Whether vector memories survive process restarts.

        True when there is no vector store, or the store persists on disk /
        remotely. False only when the embedded store degraded to an ephemeral
        ``:memory:`` instance (data is lost on restart).
        """
        if self._vector is None:
            return True
        return self._vector.is_persistent

    @property
    def has_graph(self) -> bool:
        return self._graph is not None

    def get_enabled_types(self) -> list[MemoryType]:
        types: list[MemoryType] = []
        if self.has_relational:
            types.extend([MemoryType.PROFILE, MemoryType.PROCEDURAL])
        if self._vector is not None:
            # Searchability, not dense capability: without an embedding
            # backend semantic and episodic memories live in the BM25
            # sparse mirror and stay retrievable through that channel.
            types.extend([MemoryType.SEMANTIC, MemoryType.EPISODIC])
        return types

    @property
    def approval_required(self) -> bool:
        return self._approval_required

    @property
    def consolidation_llm(self) -> BaseChatModel | None:
        """Consolidation LLM used for deduplication and consolidation passes."""
        return self._consolidation_llm
