"""Wiki clip API: a clip the fidelity gate refuses fails its job with a typed reason and triggers nothing."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.ingress import ClipRejectReason

from app.services.wiki.clip import runner
from tests.support.wiki_clip_client import (
    build_wiki_client,
    bypass_loopback_auth,
    cleanup_wiki_client,
    poll_clip_job,
)

# A news portal home (channel menu + dated headline links, no prose) and a client-rendered shell that never rendered.
_PORTAL_HTML = (
    "<html><body><div id='top'><ul>"
    + "".join(f'<li><a href="/channel/{i}">Channel {i}</a></li>' for i in range(25))
    + "</ul></div><div id='focus'><ul>"
    + "".join(
        f'<li><a href="/news/{i}">Headline {i}: the ministry announced a new round of measures this week</a>'
        f" <span>2026-12-{i + 1:02d}</span></li>"
        for i in range(8)
    )
    + "</ul></div></body></html>"
)
_SHELL_HTML = "<html><body><div id='app'></div><script>window.boot()</script></body></html>"
_ARTICLE_HTML = (
    "<html><body><nav><ul>"
    + "".join(f'<li><a href="/n/{i}">Nav {i}</a></li>' for i in range(10))
    + "</ul></nav><article><h1>Title</h1>"
    + "".join(
        f"<p>Paragraph {i} is plain prose that a reader came for, long enough to count as a body row of the page.</p>"
        for i in range(10)
    )
    + "</article></body></html>"
)
_EMPTY_BODY_MESSAGE = "Clip rejected: the page has no readable body"
_NAVIGATION_ONLY_MESSAGE = "Clip rejected: the page is mostly navigation links; select the content and clip the selection"


def _vault_files(structure: WikiStructure) -> set[Path]:
    return {path for path in structure.base_dir.rglob("*") if path.is_file()}


@pytest.fixture(autouse=True)
def _bypass_auth() -> Iterator[None]:
    with bypass_loopback_auth():
        yield


@pytest.mark.parametrize(
    ("clip_mode", "html", "reason", "message"),
    [
        pytest.param("full_page", _PORTAL_HTML, "navigation_only", _NAVIGATION_ONLY_MESSAGE, id="portal"),
        pytest.param("full_page", _SHELL_HTML, "empty_body", _EMPTY_BODY_MESSAGE, id="shell"),
        pytest.param("selection", "", "empty_body", _EMPTY_BODY_MESSAGE, id="empty-selection"),
    ],
)
def test_wiki_clip_rejected_clip_fails_the_job_and_triggers_nothing(
    tmp_path: Path, clip_mode: str, html: str, reason: str, message: str
) -> None:
    client, archiver, structure = build_wiki_client(tmp_path)
    try:
        before = _vault_files(structure)
        with (
            patch("app.services.wiki.dedup_runner.schedule_wiki_dedup_scan", return_value=None) as schedule_dedup,
            patch(
                "app.services.wiki.ingest_events.publish_wiki_ingest_snapshot",
                new_callable=AsyncMock,
            ) as publish_snapshot,
            patch.object(archiver._compiler, "start_background_worker") as start_worker,
        ):
            response = client.post(
                "/api/v1/wiki/clip",
                data={
                    "source_url": f"https://example.com/rejected-{reason}-{clip_mode}",
                    "title": "Rejected",
                    "clip_mode": clip_mode,
                    "html": html,
                    "queue_compile": "true",
                },
            )
            assert response.status_code == 202
            final = poll_clip_job(client, response.json()["job_id"])

        # An extension that predates `rejected_reason` shows `error_message` for a failed job and nothing else.
        assert final["state"] == "failed"
        assert final["error_message"] == message
        assert final["rejected_reason"] == reason
        assert final["written"] is False
        assert final["conflict"] is False and final["security_blocked"] is False
        assert _vault_files(structure) == before
        assert archiver._queue.get_stats()["pending"] == 0
        start_worker.assert_not_called()
        schedule_dedup.assert_not_called()
        publish_snapshot.assert_not_awaited()
    finally:
        cleanup_wiki_client(client)


@pytest.mark.parametrize(
    ("clip_mode", "html"),
    [
        pytest.param("selection", _PORTAL_HTML, id="portal-as-selection"),
        pytest.param("full_page", _ARTICLE_HTML, id="article"),
    ],
)
def test_wiki_clip_accepted_clip_has_no_rejected_reason(tmp_path: Path, clip_mode: str, html: str) -> None:
    client, _archiver, structure = build_wiki_client(tmp_path)
    try:
        with patch("app.services.wiki.dedup_runner.schedule_wiki_dedup_scan", return_value=None):
            response = client.post(
                "/api/v1/wiki/clip",
                data={
                    "source_url": f"https://example.com/accepted-{clip_mode}",
                    "title": "Accepted",
                    "clip_mode": clip_mode,
                    "html": html,
                    "queue_compile": "false",
                },
            )
            assert response.status_code == 202
            final = poll_clip_job(client, response.json()["job_id"])

        assert final["state"] == "succeeded"
        assert final["written"] is True
        assert final["rejected_reason"] is None
        assert final["error_message"] == ""
        assert structure.get_raw_file_path(str(final["relative_path"])).is_file()
    finally:
        cleanup_wiki_client(client)


def test_every_clip_reject_reason_has_a_job_message() -> None:
    assert set(runner._REJECT_MESSAGES) == set(ClipRejectReason)
