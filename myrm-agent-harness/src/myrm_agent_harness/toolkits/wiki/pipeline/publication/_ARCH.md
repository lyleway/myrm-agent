# publication/

## Overview
Wiki Publish Gate (WPG) SSOT. All published concept writes and indexer upserts route through
`publish_concept_article`. Pending SQLite drafts are promoted on approve via the same path.
`gate.py` adds the deterministic fail-closed routing gate: LLM-originated writes (agent tools,
chat capture) stage as pending drafts; only human origins auto-publish; unknown origins fail
closed to staging. Post-approval paths (pending approve, synthesis backlinks) and deterministic
maintenance repairs keep direct publish by design.
Move/rename reindexes via `reindex_concepts_after_move` (frontmatter-aware, no publish stamp; synchronizes referencing inbound links and graph edges).
New pending drafts demote stale published articles via `stale_guard`.
`repair_publication_status` grandfathers missing `publish_status` only; explicit draft/blocked pages are preserved.
A pending draft replaces its whole page on approve, so it is bound to the page it was written against:
`draft_base` fingerprints the page text, staging records the fingerprint, and approve compares it while
holding the per-vault `vault_lock`, which the apply service holds as well while it reads, transforms and
stages or publishes a page. A page edited after the draft was written refuses the approval
(`PageChangedSinceDraftError`) and the draft stays pending. Routine maintenance rewrites of a page (backlinks,
link discovery) re-bind the drafts pending for it (`rebind_pending_base`), so they do not refuse a draft.
An approval that fails after it began rewriting the page re-binds its draft to the page it left, so the
attempt can be retried; a refused approval re-binds nothing.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Re-exports publish, draft-base and vault-lock API | ✅ |
| gate.py | Core | Deterministic fail-closed publication routing: `PublicationOrigin`, `evaluate_publication_decision`, `route_concept_publication` (LLM origins stage a draft bound to the page on disk, human origins publish) | ✅ |
| publish.py | Core | `publish_concept_article`, `repair_publication_status`, outcome types | ✅ |
| stale_guard.py | Core | Stale source detection, demote on pending stage, `StalePendingApprovalError` on approve | ✅ |
| draft_base.py | Core | Page fingerprint (`fingerprint_page_text`, `read_page_fingerprint`; `None` = no page) and the approve-time check `assert_page_matches_draft_base` raising `PageChangedSinceDraftError` | ✅ |
| vault_lock.py | Core | `vault_lock`: one `asyncio.Lock` per vault directory, held by the apply service and by pending approve; not reentrant, so a holder must not call another holder | ✅ |
| path_change.py | Core | `ConceptPathMapping`, `reindex_concepts_after_move` for vault move/rename; skips directory sidecars and synchronizes referencing concept FTS and wiki graph edges | ✅ |

## Key Dependencies

- `core.frontmatter_contract` (type + publish_status validation/stamp)
- `core.structure` (vault paths)
- `retrieval.indexer` (FTS/Qdrant upsert on publish)
