"""Chrome E2E: wiki browser clip → raw/ via live API.

Clips go in through the same multipart contract the browser extension uses. A page with nothing worth keeping (a shell that
never rendered, a navigation portal) ends its job ``failed`` with a ``rejected_reason`` and leaves nothing behind: no raw
file, no compile queue entry. Selecting the content and clipping the selection, the way out the rejection points to, is
accepted for the very same ``source_url``.
"""

from __future__ import annotations

import os
import sys
import uuid

import pytest

_LIB = os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "dev", "lib")
if _LIB not in sys.path:
    sys.path.insert(0, os.path.normpath(_LIB))

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    get_e2e_api_url,
    http_json,
    prepare_e2e_ui_session,
)
from tests.support.wiki_clip_e2e import (  # noqa: E402
    article_html,
    assert_unreadable_pages_leave_nothing,
    clip_page,
    multipart_clip_post,
    poll_clip_job,
    portal_headlines_html,
    wiki_stats,
)


def _run_clip_api_assertions(api_url: str) -> None:
    stats_before = http_json("GET", f"{api_url.rstrip('/')}/api/v1/wiki/stats")
    assert isinstance(stats_before, dict)
    raw_before = int(stats_before.get("total_raw_files", 0))

    accepted = multipart_clip_post(
        api_url,
        {
            "source_url": f"https://example.com/e2e-clip-article-{uuid.uuid4().hex[:8]}",
            "title": "E2E Clip Article",
            "clip_mode": "full_page",
            "html": "<article><h1>E2E Clip</h1><p>Chrome E2E HTML clip body.</p></article>",
            "markdown": "",
            "queue_compile": "false",
        },
    )
    job_id = str(accepted.get("job_id", ""))
    assert job_id

    final = poll_clip_job(api_url, job_id)
    assert final.get("state") == "succeeded", final
    assert final.get("written") is True, final
    rel_path = str(final.get("relative_path", ""))
    assert rel_path

    stats_after = http_json("GET", f"{api_url.rstrip('/')}/api/v1/wiki/stats")
    assert isinstance(stats_after, dict)
    assert int(stats_after.get("total_raw_files", 0)) >= raw_before + 1


def _create_clip_e2e_agent(api_url: str) -> str:
    suffix = uuid.uuid4().hex[:8]
    payload = {
        "name": f"Wiki Clip E2E {suffix}",
        "description": "Chrome E2E scoped wiki clip agent",
        "system_prompt": "E2E wiki clip scoped vault test agent.",
        "skill_ids": [],
        "mcp_ids": [],
    }
    created = http_json("POST", f"{api_url.rstrip('/')}/api/v1/user-agents", payload)
    assert isinstance(created, dict)
    agent_id = created.get("data", {}).get("id") if isinstance(created.get("data"), dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id
    return agent_id


def _run_clip_agent_scoped_assertions(api_url: str) -> None:
    agent_id = _create_clip_e2e_agent(api_url)
    stats_before = wiki_stats(api_url, agent_id)
    raw_before = int(stats_before.get("total_raw_files", 0))

    accepted = multipart_clip_post(
        api_url,
        {
            "source_url": f"https://example.com/e2e-clip-agent-{uuid.uuid4().hex[:8]}",
            "title": "E2E Agent Scoped Clip",
            "clip_mode": "full_page",
            "html": "<article><h1>E2E Agent Scoped</h1><p>Scoped vault HTML body.</p></article>",
            "markdown": "",
            "queue_compile": "false",
        },
        agent_id=agent_id,
    )
    job_id = str(accepted.get("job_id", ""))
    assert job_id

    final = poll_clip_job(api_url, job_id)
    assert final.get("state") == "succeeded", final
    assert final.get("written") is True, final

    stats_after = wiki_stats(api_url, agent_id)
    assert int(stats_after.get("total_raw_files", 0)) >= raw_before + 1


def _run_clip_conflict_assertions(api_url: str) -> None:
    folder_path = "clips/manual"
    suffix = uuid.uuid4().hex[:8]
    title = f"E2E Conflict Clip {suffix}"
    source_url_first = f"https://example.com/e2e-conflict-a-{suffix}"
    source_url_second = f"https://example.com/e2e-conflict-b-{suffix}"
    accepted = multipart_clip_post(
        api_url,
        {
            "source_url": source_url_first,
            "title": title,
            "clip_mode": "full_page",
            "markdown": "# First clip",
            "folder_path": folder_path,
            "queue_compile": "false",
        },
    )
    first = poll_clip_job(api_url, str(accepted.get("job_id", "")))
    assert first.get("written") is True, first

    accepted_repeat = multipart_clip_post(
        api_url,
        {
            "source_url": source_url_second,
            "title": title,
            "clip_mode": "full_page",
            "markdown": "# Duplicate attempt",
            "folder_path": folder_path,
            "queue_compile": "false",
        },
    )
    repeat = poll_clip_job(api_url, str(accepted_repeat.get("job_id", "")))
    assert repeat.get("conflict") is True, repeat
    assert repeat.get("written") is False, repeat


def _run_clip_rejection_assertions(api_url: str) -> None:
    suffix = uuid.uuid4().hex[:8]
    raw_before = int(wiki_stats(api_url).get("total_raw_files", 0))

    portal_url = assert_unreadable_pages_leave_nothing(api_url, suffix)

    # The way out the refusal points to: the page's selection, clipped under the same source_url, is kept.
    selection = clip_page(api_url, portal_url, title="E2E Portal headlines", html=portal_headlines_html(), clip_mode="selection")
    assert selection.get("state") == "succeeded", selection
    assert selection.get("written") is True, selection
    assert selection.get("rejected_reason") is None, selection

    # A readable page between a menu and a footer is not mistaken for a portal.
    article = clip_page(
        api_url,
        f"https://example.com/e2e-article-{suffix}",
        title="E2E Article",
        html=article_html(f"The calibration code of the main telescope in logbook {suffix} is QK-{suffix.upper()}."),
    )
    assert article.get("state") == "succeeded", article
    assert article.get("written") is True, article
    assert article.get("rejected_reason") is None, article
    assert int(wiki_stats(api_url).get("total_raw_files", 0)) == raw_before + 2


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_wiki_clip_live_api_writes_raw() -> None:
    """POST /wiki/clip on live stack, poll job, assert raw count increases."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    _run_clip_api_assertions(api_url)
    _run_clip_agent_scoped_assertions(api_url)
    _run_clip_conflict_assertions(api_url)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_wiki_clip_live_api_refuses_unreadable_pages() -> None:
    """A shell page and a portal page end their jobs failed with the reason, leave no raw file and no queue entry."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    _run_clip_rejection_assertions(api_url)
