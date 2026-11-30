"""The refs a tab's snapshots handed out.

[INPUT]
- snapshot::RefInfo, RefReach, parse_ref (POS: element ref metadata, what a capture of part of the page leaves resolvable, the ref grammar)

[OUTPUT]
- RefTable: refs accumulated per document, with the elements an open layer blocks and what the browser resolves by ref
- ref_order: sort key that orders refs by frame, then by element number

[POS]
Owned by the Interactor, written by BrowserSession.snapshot (the agent's snapshot, the navigation preview and the
inspector refresh all go through it). A ref is the browser's own handle on an element, so it names the same element
in every snapshot of the same document: the table grows with each snapshot and is emptied only when the page loads a
new document. A ref whose element has since gone is not dropped here; resolving it fails loudly instead. A ref an
open layer covered in the latest snapshot is kept out of the table and remembered as blocked until the next action.
The browser resolves a ref against its latest snapshot only, so the table also remembers which refs that snapshot
still reaches, and tells the interactor when a ref of the top frame needs a whole-page capture first.
"""

from __future__ import annotations

from collections.abc import ItemsView, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.browser.snapshot import parse_ref

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.browser.snapshot import RefInfo, RefReach


def ref_order(ref: str) -> tuple[int, int, str]:
    """Sort key: frame number, element number, then the text (a ref of an unknown shape sorts last)."""
    parsed = parse_ref(ref)
    if parsed is None:
        return (1 << 30, 0, ref)
    frame, element = parsed
    return (frame, element, ref)


class RefTable:
    """Refs of one tab, accumulated per document."""

    def __init__(self, last_snapshot_url: str | None = None) -> None:
        self._refs: dict[str, RefInfo] = {}
        self._blocked: dict[str, RefInfo] = {}
        self._reach: RefReach | None = None
        self._document: str | None = None
        self.last_snapshot_url = last_snapshot_url

    def merge(
        self,
        refs: Mapping[str, RefInfo],
        *,
        blocked: Mapping[str, RefInfo],
        document: str,
        reach: RefReach | None,
        url: str,
    ) -> None:
        """Add the refs of one snapshot; a snapshot of a new document starts the table over.

        ``reach`` is what the browser resolves by ref once this snapshot is done (None: the whole document).
        """
        if document != self._document:
            self._refs.clear()
            self._document = document
        self._refs.update(refs)
        for ref in blocked:
            self._refs.pop(ref, None)
        self._blocked = dict(blocked)
        self._reach = reach
        self.last_snapshot_url = url

    def needs_page_snapshot(self, ref: str) -> bool:
        """Whether ``ref`` only resolves once the browser has captured the whole page again.

        Only a ref of the top frame qualifies: an iframe that navigated since the ref was issued gives the same ref
        strings to its new elements once it is captured, so capturing the page could bind such a ref to another element.
        """
        reach = self._reach
        if reach is None or ref in reach.refs:
            return False
        parsed = parse_ref(ref)
        return parsed is not None and parsed[0] == reach.top_frame

    def page_captured(self) -> None:
        """The browser has captured the whole page: every ref of the table resolves again."""
        self._reach = None

    def clear_blocked(self) -> None:
        """The page is about to change, so what the last snapshot saw blocked may not be blocked any more."""
        self._blocked.clear()

    def blocked(self, ref: str) -> RefInfo | None:
        """What the latest snapshot knew of ``ref`` if an open layer covered it, else None."""
        return self._blocked.get(ref)

    def get(self, ref: str) -> RefInfo | None:
        return self._refs.get(ref)

    def items(self) -> ItemsView[str, RefInfo]:
        return self._refs.items()

    def view(self) -> MappingProxyType[str, RefInfo]:
        """Read-only view of the table."""
        return MappingProxyType(self._refs)

    def ref_range(self) -> str:
        """``first-last`` of the refs in the table, or ``none``."""
        if not self._refs:
            return "none"
        return f"{min(self._refs, key=ref_order)}-{max(self._refs, key=ref_order)}"

    def __contains__(self, ref: object) -> bool:
        return ref in self._refs

    def __len__(self) -> int:
        return len(self._refs)
