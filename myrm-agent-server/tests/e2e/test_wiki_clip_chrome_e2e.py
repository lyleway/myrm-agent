"""Chrome E2E: wiki browser clip → raw/ via live API.

Clips go in through the same multipart contract the browser extension uses. A page with nothing worth keeping (a shell that
never rendered, a navigation portal) ends its job ``failed`` with a ``rejected_reason`` and leaves nothing behind: no raw
file, no compile queue entry. Selecting the content and clipping the selection, the way out the rejection points to, is
accepted for the very same ``source_url``, and so is the whole page once it has rendered; a later refusal of that page leaves
the clip written in between alone. A caller that converts the page itself is judged by its text only, and a page just under the
pruning limit is judged and written within the time the extension polls a clip job.
"""

from __future__ import annotations

import os
import sys
import time
import uuid

import pytest
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.clip_fidelity import PRUNE_MAX_HTML_BYTES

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
    assert_refused,
    assert_unreadable_pages_leave_nothing,
    clip_page,
    multipart_clip_post,
    poll_clip_job,
    portal_headlines_html,
    raw_file_count,
    shell_html,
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
    raw_before = raw_file_count(api_url, agent_id)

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

    assert raw_file_count(api_url, agent_id) >= raw_before + 1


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


def _assert_a_refused_page_is_kept_once_it_has_rendered(api_url: str, suffix: str) -> None:
    """One URL, three clips: refused as a shell, written once its article has rendered, refused again as a later shell."""
    url = f"https://example.com/e2e-retry-{suffix}"
    before = raw_file_count(api_url)

    assert_refused(clip_page(api_url, url, title="E2E Retry", html=shell_html()), "empty_body")
    assert raw_file_count(api_url) == before, "the refusal left a file a retry could collide with"

    rendered = clip_page(api_url, url, title="E2E Retry", html=article_html(f"Retry code QK-{suffix.upper()}."))
    assert rendered.get("state") == "succeeded", rendered
    assert rendered.get("written") is True, rendered
    assert raw_file_count(api_url) == before + 1

    assert_refused(clip_page(api_url, url, title="E2E Retry", html=shell_html()), "empty_body")
    assert raw_file_count(api_url) == before + 1, "a refused re-clip removed or replaced the clip written earlier"


def _assert_a_callers_own_markdown_is_judged_by_its_text_only(api_url: str, suffix: str) -> None:
    """A page the caller converted is never pruned, so a link menu is kept; a blank body is refused whoever sends it."""
    menu = "\n".join(f"- [Channel {number}](https://example.test/channel/{number})" for number in range(40))
    kept = clip_page(
        api_url,
        f"https://example.com/e2e-markdown-menu-{suffix}",
        title="E2E Own Markdown",
        markdown=f"{menu}\n\nOne closing line of prose.",
    )
    assert kept.get("state") == "succeeded", kept
    assert kept.get("written") is True, kept
    assert kept.get("rejected_reason") is None, kept

    blank = clip_page(api_url, f"https://example.com/e2e-markdown-blank-{suffix}", title="E2E Blank Markdown", markdown="  \n")
    assert_refused(blank, "empty_body")


def _large_article_html(paragraphs: int) -> str:
    body = "".join(
        f"<p>Entry {number}: the survey logged {number * 7} readings across the northern ridge before the instruments were "
        "recalibrated against the reference station and the results were filed with the observatory archive.</p>"
        for number in range(paragraphs)
    )
    return f"<article><h1>Large logbook</h1>{body}</article>"


def _assert_a_page_near_the_prune_limit_is_judged_within_the_extensions_polling_budget(api_url: str, suffix: str) -> None:
    """The judgement runs on every full-page clip: a page just under the pruning limit must still finish while the extension polls.

    The extension polls a clip job for 60 x 500 ms and ``poll_clip_job`` waits as long, so a job that does not finish raises.
    """
    html = _large_article_html(3500)
    size = len(html.encode("utf-8"))
    assert 0.9 * PRUNE_MAX_HTML_BYTES < size <= PRUNE_MAX_HTML_BYTES, (
        "the page must be large and still be pruned for the judgement"
    )

    started = time.monotonic()
    job = clip_page(api_url, f"https://example.com/e2e-large-{suffix}", title="E2E Large Article", html=html)
    elapsed = time.monotonic() - started

    assert job.get("state") == "succeeded", job
    assert job.get("written") is True, job
    print(f"E2E_WIKI_CLIP_LARGE_PAGE: bytes={size} job_seconds={elapsed:.1f}", flush=True)


def _run_clip_rejection_assertions(api_url: str) -> None:
    suffix = uuid.uuid4().hex[:8]
    raw_before = raw_file_count(api_url)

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

    _assert_a_refused_page_is_kept_once_it_has_rendered(api_url, suffix)
    _assert_a_callers_own_markdown_is_judged_by_its_text_only(api_url, suffix)
    _assert_a_page_near_the_prune_limit_is_judged_within_the_extensions_polling_budget(api_url, suffix)
    assert raw_file_count(api_url) == raw_before + 5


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
    """A shell page and a portal page end their jobs failed with the reason, leave no raw file and no queue entry, and are kept once readable."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    _run_clip_rejection_assertions(api_url)
