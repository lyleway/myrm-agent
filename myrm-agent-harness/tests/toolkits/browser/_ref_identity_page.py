"""Pages, click log, ref lookup and an approving gate shared by the real-Chromium ref contract tests.

A page opened with `open_page` logs which element received a click into a `data-clicks` attribute of `<body>` (the DOM
is the one thing the page's scripts and Patchright's isolated evaluation world share), so a wrong click target is a
failed assertion and not a guess.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping

import pytest
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.session.snapshot_result import SnapshotResult
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo
from myrm_agent_harness.toolkits.browser.tools import semantic_dom_hitl

CLICK_LOG = "<script>const log=(el)=>{document.body.dataset.clicks+=el.dataset.id+','};</script>"
ICON = '<svg width="8" height="8"><rect width="8" height="8"/></svg>'
_ROWS = "".join(
    f'<tr data-id="r{n}"><td>INV-100{n}</td><td><button onclick="del(this)">Delete</button></td></tr>'
    for n in range(1, 7)
)
ROWS_PAGE = (
    "<h1>Pending invoices</h1><table><tbody>"
    + _ROWS
    + "</tbody></table><script>function del(b){const tr=b.closest('tr');log(tr);tr.remove();}</script>"
)
PASSWORD = "s3cretPW"


def approve_everything(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """The approval gate answers yes to everything; the result lists the elements it was asked about."""
    asked: list[dict[str, str]] = []

    async def record_and_approve(**kwargs: object) -> None:
        element = kwargs["element"]
        assert isinstance(element, dict)
        asked.append({"role": element["role"], "name": element["name"]})

    monkeypatch.setattr(semantic_dom_hitl, "_require_hitl_approval", record_and_approve)
    return asked


async def open_page(session: BrowserSession, body: str) -> Page:
    page = session.get_active_page()
    await page.set_content(f'<!DOCTYPE html><html><body data-clicks="">{CLICK_LOG}{body}</body></html>')
    return page


async def clicks(page: Page) -> list[str]:
    return [click for click in (await page.evaluate("document.body.dataset.clicks")).split(",") if click]


def srcdoc(inner_html: str) -> str:
    return f'srcdoc="{html.escape(inner_html)}"'


def refs_of(result: SnapshotResult, role: str, name: str | None = None) -> list[str]:
    """The refs of a snapshot for one role (and name), in document order."""
    return [ref for ref, info in result.refs.items() if info.role == role and (name is None or info.name == name)]


def ref_of(result: SnapshotResult, role: str, name: str) -> str:
    refs = refs_of(result, role, name)
    assert refs, f"no {role} {name!r} in the ref table: {dict(result.refs)}"
    return refs[0]


def ref_in_text(tree: str, fragment: str) -> str:
    """The ref a model reads off the rendered line that holds `fragment`."""
    line = next(line for line in tree.splitlines() if fragment in line)
    found = re.search(r"\[ref=([^\]]+)\]", line)
    assert found is not None, f"no ref on line: {line!r}"
    return found.group(1)


def by_identity(refs: Mapping[str, RefInfo]) -> dict[tuple[str, str, int], str]:
    """Ref per (role, name, occurrence): what a ref means, independent of its spelling."""
    seen: dict[tuple[str, str], int] = {}
    identity: dict[tuple[str, str, int], str] = {}
    for ref, info in refs.items():
        key = (info.role, info.name)
        identity[(*key, seen.get(key, 0))] = ref
        seen[key] = seen.get(key, 0) + 1
    return identity
