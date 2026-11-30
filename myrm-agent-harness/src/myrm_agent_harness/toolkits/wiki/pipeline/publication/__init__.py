"""Wiki publication gate — single write path for published concept pages.

[INPUT]
- .draft_base::PageChangedSinceDraftError, assert_page_matches_draft_base, fingerprint_page_text, read_page_fingerprint (POS: the page a pending draft was written against)
- .gate::PublicationOrigin, PublicationDecision, PublicationRouteResult, evaluate_publication_decision, route_concept_publication (POS: deterministic publish routing)
- .path_change::ConceptPathMapping, reindex_concepts_after_move (POS: concept move reindexing)
- .publish::ArticlePublishOutcome, publish_concept_article, repair_publication_status (POS: WPG publish SSOT)
- .stale_guard::StalePendingApprovalError, demote_stale_published_article, sources_newer_than_article (POS: stale guard and demotion)
- .vault_lock::vault_lock (POS: per-vault lock held by the apply service and by draft approval)

[OUTPUT]
- ArticlePublishOutcome, ConceptPathMapping, PageChangedSinceDraftError, PublicationDecision, PublicationOrigin, PublicationRouteResult, StalePendingApprovalError, assert_page_matches_draft_base, demote_stale_published_article, evaluate_publication_decision, fingerprint_page_text, publish_concept_article, read_page_fingerprint, reindex_concepts_after_move, repair_publication_status, route_concept_publication, sources_newer_than_article, vault_lock

[POS]
Wiki Publication Gate 模块入口。提供概念页面发布、确定性发布路由、过时降级与重命名重索引统一门面。
"""

from .draft_base import (
    PageChangedSinceDraftError,
    assert_page_matches_draft_base,
    fingerprint_page_text,
    read_page_fingerprint,
)
from .gate import (
    PublicationDecision,
    PublicationOrigin,
    PublicationRouteResult,
    evaluate_publication_decision,
    route_concept_publication,
)
from .path_change import ConceptPathMapping, reindex_concepts_after_move
from .publish import ArticlePublishOutcome, publish_concept_article, repair_publication_status
from .stale_guard import (
    StalePendingApprovalError,
    demote_stale_published_article,
    sources_newer_than_article,
)
from .vault_lock import vault_lock

__all__ = [
    "ArticlePublishOutcome",
    "ConceptPathMapping",
    "PageChangedSinceDraftError",
    "PublicationDecision",
    "PublicationOrigin",
    "PublicationRouteResult",
    "StalePendingApprovalError",
    "assert_page_matches_draft_base",
    "demote_stale_published_article",
    "evaluate_publication_decision",
    "fingerprint_page_text",
    "publish_concept_article",
    "read_page_fingerprint",
    "reindex_concepts_after_move",
    "repair_publication_status",
    "route_concept_publication",
    "sources_newer_than_article",
    "vault_lock",
]
