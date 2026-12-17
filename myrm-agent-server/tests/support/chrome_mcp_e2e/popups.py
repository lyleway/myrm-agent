"""The windows a page opens in the E2E Chrome, found and read by their DevTools target.

A popup, such as the authorization window a button opens with ``window.open``, is a page of the same browser that the
orchestrator holds no lease for. The checks on it list the pages over the remote-debugging HTTP endpoint and talk to the one
they find over a session of its own, so the popup is judged the way the user sees it: where it went and whether it closed
itself.
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from .devtools_session import chrome_devtools_port, target_devtools_session

_POLL_SEC = 0.1


@dataclass(frozen=True)
class PageTarget:
    """One page the E2E Chrome has open."""

    target_id: str
    url: str


def page_targets() -> list[PageTarget]:
    """Every page of the browser, whichever session or window it belongs to."""
    with urllib.request.urlopen(f"http://127.0.0.1:{chrome_devtools_port()}/json/list", timeout=5) as response:
        listed: list[dict[str, object]] = json.load(response)
    return [PageTarget(str(target["id"]), str(target.get("url", ""))) for target in listed if target.get("type") == "page"]


def _wait_for[Found](look: Callable[[], Found | None], *, timeout_sec: float, failure: str) -> Found:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if (found := look()) is not None:
            return found
        time.sleep(_POLL_SEC)
    raise AssertionError(failure)


def wait_for_page_target(url_contains: str, *, timeout_sec: float) -> PageTarget:
    """The page whose URL contains ``url_contains``, once the browser has opened it."""

    def look() -> PageTarget | None:
        return next((target for target in page_targets() if url_contains in target.url), None)

    return _wait_for(
        look, timeout_sec=timeout_sec, failure=f"no page with {url_contains!r} in its URL opened within {timeout_sec}s"
    )


def follow_until_closed(target_id: str, *, timeout_sec: float) -> list[str]:
    """The URLs the page showed, in order, until it closed itself; fails when it is still open after ``timeout_sec``."""
    shown: list[str] = []

    def closed() -> bool | None:
        current = next((target for target in page_targets() if target.target_id == target_id), None)
        if current is None:
            return True
        if not shown or shown[-1] != current.url:
            shown.append(current.url)
        return None

    _wait_for(closed, timeout_sec=timeout_sec, failure=f"page {target_id} is still open after {timeout_sec}s, it showed {shown}")
    return shown


def is_open(target_id: str) -> bool:
    return any(target.target_id == target_id for target in page_targets())


def close_page_target(target_id: str) -> None:
    """Close the page the way the browser's own endpoint does; a page that is gone already is not an error."""
    if is_open(target_id):
        urllib.request.urlopen(f"http://127.0.0.1:{chrome_devtools_port()}/json/close/{target_id}", timeout=5).close()


def evaluate_in_target(target_id: str, expression: str) -> object:
    """Run ``expression`` in the page and return its value."""
    with target_devtools_session(target_id) as session:
        outcome = session.call("Runtime.evaluate", {"expression": expression, "returnByValue": True}).get("result")
    assert isinstance(outcome, dict), f"the page answered no result: {outcome}"
    return outcome.get("value")
