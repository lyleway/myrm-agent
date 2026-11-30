"""A page that loses the server while a compaction goes on, and what is held of that compaction afterwards.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers, http_json, wait_for_state)

[OUTPUT]
- cut_compaction_polls() / restore_compaction_polls(): every poll of a compaction run the page makes from now on fails as a dropped connection does, until restored
- read_cut_polls(): how many polls the cut refused and how long, by the page's own clock, it went on asking
- wait_for_compact_run_id(): the run id the server named for the compaction the page started, once the page has it
- read_run() / wait_for_run_end(): a run as the backend, or the proxy in front of it, reports it, now and once it has left ``running``

[POS]
A compaction outlives a page: the server runs it on its own, and the page only asks for it by its id. A test of what the
page does when that asking fails, or when the page is gone, therefore needs the page's polls cut without touching the
server, and the run read from the server on its own afterwards. The cut sits on the page's ``fetch`` above the request
recorder, so the recorder sees what the page saw: the start of the compaction, and no poll.
"""

from __future__ import annotations

import time

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, http_json, wait_for_state

# The start request passes; a poll of a run (`/chats/{id}/compact/runs/{run id}`) is refused as a network failure is: the
# promise rejects with the TypeError a browser throws when it cannot reach the server.
_CUT_POLLS_JS = r"""(() => {
  const cut = (window.__e2eCutPolls ??= { cutting: false, refused: 0, firstAtMs: null, lastAtMs: null });
  if (!window.__e2eFetchBeforeCut) {
    window.__e2eFetchBeforeCut = window.fetch.bind(window);
    window.fetch = (input, init) => {
      const target = typeof input === 'string' ? input : input instanceof Request ? input.url : String(input);
      if (cut.cutting && /\/chats\/[^/]+\/compact\/runs\/[^/]+$/.test(new URL(target, location.href).pathname)) {
        const now = performance.now();
        cut.refused += 1;
        cut.firstAtMs ??= now;
        cut.lastAtMs = now;
        return Promise.reject(new TypeError('Failed to fetch'));
      }
      return window.__e2eFetchBeforeCut(input, init);
    };
  }
  cut.cutting = true;
  return { ready: true };
})()"""

_RESTORE_POLLS_JS = "(() => { if (window.__e2eCutPolls) window.__e2eCutPolls.cutting = false; return { ready: true }; })()"

_RUN_ID_JS = """((index) => {
  const runId = (window.__e2eCompactRequests ?? [])[index]?.runId ?? null;
  return { ready: typeof runId === 'string', runId };
})"""


def cut_compaction_polls(client: ChromeMcpClient, page: McpPage) -> None:
    """Refuse every poll of a compaction run the page makes from now on; the request that starts a compaction still goes through."""
    cut = client.evaluate(page, _CUT_POLLS_JS, timeout_sec=15.0)
    assert isinstance(cut, dict) and cut.get("ready") is True, f"the polls were not cut: {cut!r}"


def restore_compaction_polls(client: ChromeMcpClient, page: McpPage) -> None:
    restored = client.evaluate(page, _RESTORE_POLLS_JS, timeout_sec=15.0)
    assert isinstance(restored, dict) and restored.get("ready") is True, f"the polls were not restored: {restored!r}"


def read_cut_polls(client: ChromeMcpClient, page: McpPage) -> tuple[int, float]:
    """The polls the cut refused and the seconds, on the page's clock, from the first refusal to the last."""
    seen = client.evaluate(page, "(() => ({ cut: window.__e2eCutPolls ?? null }))()", timeout_sec=15.0)
    cut = seen.get("cut") if isinstance(seen, dict) else None
    assert isinstance(cut, dict), f"the cut was lost with the page: {seen!r}"
    first, last, refused = cut.get("firstAtMs"), cut.get("lastAtMs"), cut.get("refused")
    assert isinstance(first, int | float) and isinstance(last, int | float) and isinstance(refused, int), (
        f"the cut refused no poll: {cut!r}"
    )
    return refused, (last - first) / 1000.0


def wait_for_compact_run_id(client: ChromeMcpClient, page: McpPage, page_url: str, *, index: int = 0) -> str:
    """The run id the server named for the ``index``-th compaction the page started; it comes with the 202 of the request."""
    named = wait_for_state(client, page, f"({_RUN_ID_JS})({index})", timeout_sec=30.0, page_url=page_url)
    run_id = named.get("runId")
    assert isinstance(run_id, str), named
    return run_id


def read_run(base_url: str, chat_id: str, run_id: str) -> dict[str, object]:
    """The ``data`` of ``GET /chats/{chat_id}/compact/runs/{run_id}``: the run's state and, once it ended, its result or failure.

    ``base_url`` is the backend itself or the proxy in front of it, whichever the request is to go through.
    """
    body = http_json("GET", f"{base_url}/api/v1/chats/{chat_id}/compact/runs/{run_id}")
    data = body.get("data") if isinstance(body, dict) else None
    assert isinstance(data, dict), f"the server gave no run for {run_id}: {body!r}"
    return data


def wait_for_run_end(base_url: str, chat_id: str, run_id: str, *, timeout_sec: float) -> dict[str, object]:
    """Ask for the run until it has left ``running``, whatever any page is doing."""
    deadline = time.monotonic() + timeout_sec
    while (data := read_run(base_url, chat_id, run_id)).get("status") == "running":
        assert time.monotonic() < deadline, f"the compaction {run_id} was still running after {timeout_sec:.0f} s"
        time.sleep(2.0)
    return data
