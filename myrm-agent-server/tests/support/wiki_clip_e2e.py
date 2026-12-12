"""The wiki clip as the browser extension speaks it, against a live stack, and the page shapes the clip gate judges.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: Shared real-Chrome MCP helpers for formal UI E2E tests)

[OUTPUT]
- multipart_clip_post() / poll_clip_job() / clip_page(): one clip through the extension's multipart contract and its finished job
- wiki_stats() / queue_stats() / counter() / raw_file_count(): the vault counters and the compile queue counters, of the default
  vault or of one agent's, and one of them as a whole number
- assert_refused() / assert_unreadable_pages_leave_nothing(): a refused clip ends failed with its reason and leaves no raw file
  and no queue entry, although it asked for a compile
- shell_html() / portal_html() / portal_headlines_html() / article_html(): the page shapes the clip gate judges, as the
  extension sends them (the body's innerHTML)

[POS]
Shared by the wiki clip Chrome E2E files: the contract and the pages live here once, and each file declares only its scenario.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.client import HTTPResponse
from typing import cast

from tests.support.chrome_mcp_e2e import guarded_urlopen, http_json


def multipart_clip_post(
    api_url: str,
    fields: dict[str, str],
    *,
    agent_id: str | None = None,
) -> dict[str, object]:
    boundary = uuid.uuid4().hex
    body = bytearray()
    for key, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())

    clip_url = f"{api_url.rstrip('/')}/api/v1/wiki/clip"
    if agent_id:
        clip_url = f"{clip_url}?agent_id={urllib.parse.quote(agent_id, safe='')}"

    request = urllib.request.Request(  # noqa: S310 - loopback E2E only
        clip_url,
        data=bytes(body),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with cast("HTTPResponse", guarded_urlopen(request, timeout_sec=30.0)) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
        raise AssertionError(f"clip POST failed status={status} body={raw!r}") from exc

    if status != 202:
        raise AssertionError(f"clip POST expected 202 got {status}: {raw!r}")
    payload = json.loads(raw.decode("utf-8"))
    assert isinstance(payload, dict)
    return payload


def poll_clip_job(api_url: str, job_id: str, *, timeout_sec: float = 30.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        payload = http_json(
            "GET",
            f"{api_url.rstrip('/')}/api/v1/wiki/clip/{job_id}",
            expected_statuses=frozenset({200}),
        )
        assert isinstance(payload, dict)
        last = payload
        state = str(payload.get("state", ""))
        if state in {"succeeded", "failed"}:
            return payload
        time.sleep(0.5)
    raise AssertionError(f"clip job timed out: {last}")


def clip_page(
    api_url: str,
    source_url: str,
    *,
    title: str,
    html: str = "",
    markdown: str = "",
    clip_mode: str = "full_page",
    queue_compile: bool = False,
    agent_id: str | None = None,
) -> dict[str, object]:
    """Clip one page through the extension's multipart contract and return its finished job.

    The extension sends the page's ``html`` and an empty ``markdown``; a REST caller may send ``markdown`` it converted itself.
    """
    accepted = multipart_clip_post(
        api_url,
        {
            "source_url": source_url,
            "title": title,
            "clip_mode": clip_mode,
            "html": html,
            "markdown": markdown,
            "queue_compile": "true" if queue_compile else "false",
        },
        agent_id=agent_id,
    )
    return poll_clip_job(api_url, str(accepted.get("job_id", "")))


def _scoped(url: str, agent_id: str | None) -> str:
    return f"{url}?agent_id={urllib.parse.quote(agent_id, safe='')}" if agent_id else url


def wiki_stats(api_url: str, agent_id: str | None = None) -> dict[str, object]:
    payload = http_json("GET", _scoped(f"{api_url.rstrip('/')}/api/v1/wiki/stats", agent_id))
    assert isinstance(payload, dict)
    return payload


def queue_stats(api_url: str, agent_id: str | None = None) -> dict[str, object]:
    payload = http_json("GET", _scoped(f"{api_url.rstrip('/')}/api/v1/wiki/queue", agent_id))
    assert isinstance(payload, dict)
    stats = payload.get("stats")
    assert isinstance(stats, dict), payload
    return stats


def counter(stats: dict[str, object], name: str) -> int:
    """One counter of a stats payload: an absent counter is 0, anything but a whole number breaks the contract."""
    value = stats.get(name, 0)
    assert isinstance(value, int), f"counter {name!r} is not a whole number: {stats}"
    return value


def raw_file_count(api_url: str, agent_id: str | None = None) -> int:
    return counter(wiki_stats(api_url, agent_id), "total_raw_files")


def assert_refused(job: dict[str, object], reason: str) -> None:
    assert job.get("state") == "failed", job
    assert job.get("rejected_reason") == reason, job
    assert job.get("written") is False, job
    assert job.get("relative_path") == "", job
    assert str(job.get("error_message", "")).startswith("Clip rejected"), job


def portal_headlines_html() -> str:
    """The dated headline list of a news portal home: what a reader would select there."""
    headlines = "".join(
        f'<li><a href="/news/{i}">Headline {i}: the ministry announced a new round of measures this week</a>'
        f" <span>2026-12-{i + 1:02d}</span></li>"
        for i in range(8)
    )
    return f"<ul>{headlines}</ul>"


def portal_html() -> str:
    """A news portal home as the extension sends it (the body's innerHTML): a channel menu and headline links, no prose."""
    menu = "".join(f'<li><a href="/channel/{i}">Channel {i}</a></li>' for i in range(25))
    return f"<div id='top'><ul>{menu}</ul></div><div id='focus'>{portal_headlines_html()}</div>"


def shell_html() -> str:
    """A client-rendered shell that never rendered: nothing a reader could see."""
    return "<div id='app'></div><script>window.boot()</script>"


def article_html(fact: str) -> str:
    """An article between a menu and a footer; ``fact`` is the one sentence a reader comes for."""
    menu = "".join(f'<li><a href="/n/{i}">Nav {i}</a></li>' for i in range(10))
    prose = "".join(
        f"<p>Paragraph {i} is plain prose that a reader came for, long enough to count as a body row of the page.</p>"
        for i in range(8)
    )
    return (
        f"<nav><ul>{menu}</ul></nav><article><h1>Observatory logbook</h1><p>{fact}</p>{prose}</article>"
        "<footer>Footer text here</footer>"
    )


def assert_unreadable_pages_leave_nothing(api_url: str, suffix: str, agent_id: str | None = None) -> str:
    """Clip a shell and a portal asking for a compile: both jobs fail with their reason, the vault and the queue stay as they were.

    Returns the portal's ``source_url``.
    """
    raw_before = raw_file_count(api_url, agent_id)
    queue_before = queue_stats(api_url, agent_id)

    portal_url = f"https://example.com/e2e-portal-{suffix}"
    shell = clip_page(
        api_url,
        f"https://example.com/e2e-shell-{suffix}",
        title="E2E Shell",
        html=shell_html(),
        queue_compile=True,
        agent_id=agent_id,
    )
    assert_refused(shell, "empty_body")
    portal = clip_page(api_url, portal_url, title="E2E Portal", html=portal_html(), queue_compile=True, agent_id=agent_id)
    assert_refused(portal, "navigation_only")

    # Nothing was stored, and nothing was queued for the model to compile although the clips asked for it.
    assert raw_file_count(api_url, agent_id) == raw_before
    assert queue_stats(api_url, agent_id) == queue_before
    return portal_url
