"""Drags from outside the page, delivered the way the browser delivers them.

A page cannot make the browser's own drag: an event built in the page is synthetic, carries its content before the drop (a
real drag withholds it until then) and triggers no default action, so it proves neither what a drop zone reads when nor
whether the browser would have opened a dropped link. ``Input.dispatchDragEvent`` hands the page a trusted drag with the
data the browser itself builds for a link, a picture, a text or a file.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: the page driver and the state waits)
- tests.support.chrome_mcp_e2e.devtools_session (POS: a DevTools session of its own on the page)

[OUTPUT]
- DragPayload / link_drag / bare_image_drag / text_drag / file_drag: what a drag carries, in the shapes Chromium builds
- TrustedDrag: one drag of a payload over a page (enter, hover, then drop or end), every event trusted
- install_drag_audit() / read_drag_audit(): what the page did about each drag event it received, judged once its dispatch ended
- DragEventRecord: one received event with the verdict of the page's handlers

[POS]
Shared by the Chrome E2E nodes that drag something onto the composer. The nodes own the scenarios; this module only moves a
drag into the page and reads back whether the page took it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, wait_for_state
from tests.support.chrome_mcp_e2e.devtools_session import DevToolsSession

# Copy, link and move: what a browser tab allows a dragged link to become.
_COPY_LINK_MOVE: Final = 1 | 2 | 16


@dataclass(frozen=True)
class DragPayload:
    """The data items (MIME type, data) a drag carries and the paths of the files it brings."""

    items: tuple[tuple[str, str], ...] = ()
    files: tuple[Path, ...] = ()


def link_drag(url: str, *, title: str = "") -> DragPayload:
    """A link, or a picture wrapped in one, dragged out of a page: Chromium offers its address in three forms and no file."""
    return DragPayload(
        items=(
            ("text/uri-list", url),
            ("text/plain", url),
            ("text/html", f'<a href="{url}">{title or url}</a>'),
        )
    )


def bare_image_drag(image_url: str) -> DragPayload:
    """A picture on its own: its address as a link and the markup around it, no file bytes."""
    return DragPayload(items=(("text/uri-list", image_url), ("text/html", f'<img src="{image_url}">')))


def text_drag(text: str) -> DragPayload:
    return DragPayload(items=(("text/plain", text),))


def file_drag(*files: Path) -> DragPayload:
    return DragPayload(files=files)


class TrustedDrag:
    """One drag of ``payload`` over the page of ``session``: enter, hover, then drop or end, each event trusted."""

    def __init__(self, session: DevToolsSession, payload: DragPayload) -> None:
        self._session = session
        self._data: dict[str, object] = {
            "items": [{"mimeType": mime, "data": data} for mime, data in payload.items],
            "files": [str(path) for path in payload.files],
            "dragOperationsMask": _COPY_LINK_MOVE,
        }

    def _send(self, kind: str, x: float, y: float) -> None:
        self._session.call("Input.dispatchDragEvent", {"type": kind, "x": x, "y": y, "data": self._data})

    def enter(self, x: float, y: float) -> None:
        self._send("dragEnter", x, y)

    def over(self, x: float, y: float) -> None:
        self._send("dragOver", x, y)

    def drop(self, x: float, y: float) -> None:
        self._send("drop", x, y)

    def cancel(self, x: float, y: float) -> None:
        """End the drag on the browser's side without a drop.

        The page is told nothing: the browser holds back the ``dragleave`` of the element last entered until the next drag
        begins, so a drag that leaves the composer must first move onto an element outside it with ``over``, which is how
        a pointer leaves in the browser too.
        """
        self._send("dragCancel", x, y)


@dataclass(frozen=True)
class DragEventRecord:
    """A drag event the page received, with what its handlers made of it."""

    kind: str
    trusted: bool
    target: str
    default_prevented: bool
    drop_effect: str | None


# The page's handlers may stop an event from reaching a bubble listener on ``window`` (React's own stopPropagation does), so
# the audit listens in the capture phase, which sees every event first, and reads the verdict in a timer, after the dispatch.
_INSTALL_JS = """(() => {
  if (window.__dragAudit) { window.__dragAudit.length = 0; return { ok: true, reused: true }; }
  const records = [];
  window.__dragAudit = records;
  const describe = (node) => {
    if (!(node instanceof Element)) return String(node);
    const editable = node.closest('textarea, input, [contenteditable]:not([contenteditable="false"])');
    return editable ? editable.tagName.toLowerCase() + ' (editable)' : node.tagName.toLowerCase();
  };
  for (const kind of ['dragenter', 'dragover', 'dragleave', 'drop']) {
    window.addEventListener(kind, (event) => {
      const record = { kind, trusted: event.isTrusted, target: describe(event.target), settled: false };
      records.push(record);
      setTimeout(() => {
        record.defaultPrevented = event.defaultPrevented;
        record.dropEffect = event.dataTransfer ? event.dataTransfer.dropEffect : null;
        record.settled = true;
      });
    }, true);
  }
  return { ok: true, reused: false };
})()"""

_READ_JS = """(() => {
  const records = window.__dragAudit ?? [];
  return { ready: records.every((record) => record.settled), records };
})()"""


def install_drag_audit(client: ChromeMcpClient, page: McpPage) -> None:
    """Start recording the drag events the page receives; a second call only empties the record."""
    installed = client.evaluate(page, _INSTALL_JS, timeout_sec=10.0)
    assert isinstance(installed, dict) and installed.get("ok") is True, installed


def read_drag_audit(client: ChromeMcpClient, page: McpPage) -> list[DragEventRecord]:
    """The events recorded since the audit was installed or last emptied, once every one of them has been judged."""
    state = wait_for_state(client, page, _READ_JS, timeout_sec=15.0)
    records = state.get("records")
    assert isinstance(records, list), state
    return [
        DragEventRecord(
            kind=str(record["kind"]),
            trusted=record["trusted"] is True,
            target=str(record["target"]),
            default_prevented=record["defaultPrevented"] is True,
            drop_effect=None if record["dropEffect"] is None else str(record["dropEffect"]),
        )
        for record in records
    ]
