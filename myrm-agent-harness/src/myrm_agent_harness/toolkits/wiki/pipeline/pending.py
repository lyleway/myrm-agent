"""Wiki HITL pending edits manager.

[INPUT]
- sqlite3 (POS: standard library database)
- typing::Literal, TypedDict (POS: standard library types)
- ..core.structure::WikiStructure (POS: database path resolution)
- .publication::assert_page_matches_draft_base, publish_concept_article, read_page_fingerprint, vault_lock (POS: publish funnel, the page a draft was written against, the lock the apply service holds too)
- myrm_agent_harness.utils.db.sqlite::add_missing_columns (POS: brings a queue written by an older release up to date without taking a held lock for an existing column)

[OUTPUT]
- WikiPendingEditsManager: SQLite-driven pending review draft manager
- PendingWikiEdit: draft type definition
- count_synthesis_pending: SQL count of Comparisons/* evolution drafts

[POS]
Implements Human-in-the-loop (HITL) knowledge review mechanism. Intercepts LLM-generated
wiki document modifications and persists them as drafts. Originals are only overwritten after
user review, preventing AI hallucinations from polluting the personal knowledge base.
Evolution synthesis pages from CCSP share the same queue under Comparisons/* paths.
A draft records the page it was written against; approval compares that page under the vault lock and
refuses the draft once the page has changed, so no edit made in between is replaced unseen. An approval that
fails after it began rewriting the page re-binds the draft to that page, so the attempt can be retried.
"""

import contextlib
import sqlite3
from collections.abc import Iterator
from typing import TYPE_CHECKING, Literal, TypedDict

from myrm_agent_harness.toolkits.wiki.core.frontmatter_contract import assert_valid_wiki_frontmatter
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.publication import (
    assert_page_matches_draft_base,
    publish_concept_article,
    read_page_fingerprint,
    vault_lock,
)
from myrm_agent_harness.utils.db.sqlite import add_missing_columns

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer


class PendingWikiEdit(TypedDict):
    id: int
    concept_name: str
    proposed_content: str
    status: Literal["pending", "approved", "rejected"]
    created_at: str
    provenance: str | None
    # Fingerprint of the page the draft was written against; ``None`` when that page did not exist.
    base_fingerprint: str | None


class WikiPendingEditsManager:
    """Manages Human-in-the-loop pending wiki edits."""

    def __init__(self, structure: WikiStructure, indexer: "WikiIndexer | None" = None):
        self._structure = structure
        self._indexer = indexer
        self.db_path = self._structure.base_dir / ".pending_edits.db"
        self._init_db()

    @contextlib.contextmanager
    def _get_conn(self) -> Iterator[sqlite3.Connection]:
        from myrm_agent_harness.utils.db.sqlite import DEFAULT, harden_connection_sync

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        harden_connection_sync(conn, DEFAULT, db_path=self.db_path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS pending_edits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    concept_name TEXT NOT NULL,
                    proposed_content TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    provenance TEXT,
                    base_fingerprint TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_status ON pending_edits(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_created_at ON pending_edits(created_at)")
            # A draft queue written by an older release lacks the provenance and base_fingerprint columns.
            add_missing_columns(conn, "pending_edits", {"provenance": "TEXT", "base_fingerprint": "TEXT"})

    async def stage_pending_edit(
        self,
        concept_name: str,
        proposed_content: str,
        *,
        base_fingerprint: str | None,
        source_files: list[str] | None = None,
        provenance: str | None = None,
    ) -> int:
        """Stage a pending draft and demote stale published articles from RAG.

        ``base_fingerprint`` is the fingerprint of the page the draft was written against (``None``: no page
        existed), taken when that page was read and before any await. Approval refuses the draft once the page
        no longer matches it.
        """
        from myrm_agent_harness.toolkits.wiki.pipeline.publication.stale_guard import (
            demote_stale_published_article,
            sources_newer_than_article,
        )

        if sources_newer_than_article(
            self._structure,
            concept_name,
            proposed_content,
            source_files=source_files,
        ):
            before_demotion = read_page_fingerprint(self._structure, concept_name)
            await demote_stale_published_article(self._structure, self._indexer, concept_name)
            if base_fingerprint == before_demotion:
                # The demotion is this draft's own rewrite of the page it is bound to. A draft written against an
                # older page keeps its base, which the page no longer matches.
                base_fingerprint = read_page_fingerprint(self._structure, concept_name)
        return self.add_pending_edit(
            concept_name, proposed_content, base_fingerprint=base_fingerprint, provenance=provenance
        )

    def add_pending_edit(
        self,
        concept_name: str,
        proposed_content: str,
        *,
        base_fingerprint: str | None = None,
        provenance: str | None = None,
    ) -> int:
        """Add a new draft edit. If one exists for the same concept, overwrite it.

        A draft added without ``base_fingerprint`` claims the page did not exist, so it cannot replace a page.
        """
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE pending_edits SET status = 'rejected' WHERE concept_name = ? AND status = 'pending'",
                (concept_name,),
            )
            cursor = conn.execute(
                """
                INSERT INTO pending_edits (concept_name, proposed_content, status, created_at, provenance, base_fingerprint)
                VALUES (?, ?, 'pending', CURRENT_TIMESTAMP, ?, ?)
                """,
                (concept_name, proposed_content, provenance, base_fingerprint),
            )
            return cursor.lastrowid or 0

    def rebind_pending_base(self, concept_name: str, *, previous: str | None, current: str | None) -> None:
        """Keep a pending draft bound to its page across a maintenance rewrite of that page.

        Only a draft still bound to ``previous`` moves to ``current``; a draft whose page somebody else edited is
        stale already and stays so.
        """
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE pending_edits SET base_fingerprint = ? "
                "WHERE concept_name = ? AND status = 'pending' AND base_fingerprint IS ?",
                (current, concept_name, previous),
            )

    def get_pending_edits(self, limit: int = 50, offset: int = 0) -> list[PendingWikiEdit]:
        """Get one page of pending drafts, newest first (id tiebreaker; offset skips older pages)."""
        with self._get_conn() as conn:
            cursor = conn.execute(
                "SELECT * FROM pending_edits WHERE status = 'pending' ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            )
            # The type ignore is needed because sqlite3.Row isn't exactly matching TypedDict
            return [dict(row) for row in cursor.fetchall()]  # type: ignore

    def get_edits_created_since(self, since: str, *, limit: int = 500, offset: int = 0) -> list[PendingWikiEdit]:
        """Get one page of drafts created at-or-after ``since`` regardless of current status.

        ``since`` is a SQLite-comparable UTC timestamp (``YYYY-MM-DD HH:MM:SS``
        or a date prefix). Unlike get_pending_edits, approved/rejected drafts stay
        visible so callers can report what a pipeline actually produced within a
        time window instead of only what is still awaiting review. Pages follow
        the same newest-first ordering (id as the created_at tiebreaker), so
        exhausting offsets yields every row exactly once.
        """
        with self._get_conn() as conn:
            cursor = conn.execute(
                "SELECT * FROM pending_edits WHERE created_at >= ? ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (since, limit, offset),
            )
            # The type ignore is needed because sqlite3.Row isn't exactly matching TypedDict
            return [dict(row) for row in cursor.fetchall()]  # type: ignore

    async def approve_edit(self, edit_id: int, modified_content: str | None = None) -> bool:
        """Approve an edit, write to file system, and upsert FTS5 index.

        Returns True if successful, False when no such draft is pending (including one a concurrent approval
        has just taken). A failure after the page write leaves the draft pending and bound to the page the
        attempt left, so the approval can be retried.

        Raises:
            StalePendingApprovalError: linked raw sources are newer than the page.
            PageChangedSinceDraftError: the page is no longer the one the draft was written against.
        """
        from myrm_agent_harness.toolkits.wiki.pipeline.publication.stale_guard import (
            StalePendingApprovalError,
            sources_newer_than_article,
        )

        # Reading the draft, comparing its page and replacing it hold the lock the apply service holds across its
        # own read and write: no edit lands between them, and a second approval finds the draft already approved.
        async with vault_lock(self._structure.base_dir):
            with self._get_conn() as conn:
                row = conn.execute(
                    "SELECT concept_name, proposed_content, base_fingerprint FROM pending_edits "
                    "WHERE id = ? AND status = 'pending'",
                    (edit_id,),
                ).fetchone()
            if not row:
                return False

            concept_name = row["concept_name"]
            # Use modified_content if provided by user inline editing, otherwise use original draft
            final_content = modified_content if modified_content is not None else row["proposed_content"]

            assert_valid_wiki_frontmatter(final_content)
            if sources_newer_than_article(self._structure, concept_name, final_content):
                raise StalePendingApprovalError(
                    "Source files updated since this draft was staged. Recompile before approving."
                )
            assert_page_matches_draft_base(self._structure, concept_name, row["base_fingerprint"])

            try:
                await publish_concept_article(
                    self._structure,
                    self._indexer,
                    concept_name,
                    final_content,
                )
                await self._link_synthesis_backlinks(concept_name, final_content)

                with self._get_conn() as conn:
                    conn.execute("UPDATE pending_edits SET status = 'approved' WHERE id = ?", (edit_id,))
            except BaseException:
                self._rebind_to_current_page(concept_name, previous=row["base_fingerprint"])
                raise
        return True

    def _rebind_to_current_page(self, concept_name: str, *, previous: str | None) -> None:
        """Keep a draft approvable after its own approval failed behind the page write.

        The failed attempt may have rewritten the page (the write landed and a later step failed, or the write
        died half-way). That change is the attempt's own, so its retry has to pass the base check. When the new
        base cannot be recorded the draft stays bound to the old page and is refused, the safe side.
        """
        with contextlib.suppress(sqlite3.Error, OSError):
            self.rebind_pending_base(
                concept_name, previous=previous, current=read_page_fingerprint(self._structure, concept_name)
            )

    async def _link_synthesis_backlinks(self, synthesis_concept_name: str, synthesis_content: str) -> None:
        """Link the pages an approved synthesis page is about back to it.

        The backlink is maintenance, not an edit of what a page says, so a draft written against a linked page
        before the backlink stays bound to that page.
        """
        from myrm_agent_harness.toolkits.wiki.pipeline.contradiction_synthesis import (
            apply_synthesis_backlinks,
            parse_synthesis_backlink_targets,
        )

        linked_before = {
            name: read_page_fingerprint(self._structure, name)
            for name in parse_synthesis_backlink_targets(synthesis_content)
        }
        await apply_synthesis_backlinks(
            self._structure,
            self._indexer,
            synthesis_concept_name=synthesis_concept_name,
            synthesis_content=synthesis_content,
        )
        for name, previous in linked_before.items():
            current = read_page_fingerprint(self._structure, name)
            if current != previous:
                self.rebind_pending_base(name, previous=previous, current=current)

    def reject_edit(self, edit_id: int) -> bool:
        """Reject an edit."""
        with self._get_conn() as conn:
            cursor = conn.execute(
                "UPDATE pending_edits SET status = 'rejected' WHERE id = ? AND status = 'pending'", (edit_id,)
            )
            return int(cursor.rowcount) > 0

    def count_synthesis_pending(self) -> int:
        """Count pending evolution synthesis drafts (Comparisons/.../Evolution)."""
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM pending_edits
                WHERE status = 'pending' AND concept_name LIKE 'Comparisons/%'
                """
            )
            row = cursor.fetchone()
            return int(row["count"]) if row else 0

    def get_stats(self) -> dict[str, int]:
        """Get stats for pending edits."""
        with self._get_conn() as conn:
            cursor = conn.execute("SELECT status, COUNT(*) as count FROM pending_edits GROUP BY status")
            stats = {"pending": 0, "approved": 0, "rejected": 0}
            for row in cursor.fetchall():
                status = row["status"]
                if status in stats:
                    stats[status] = row["count"]
            return stats
