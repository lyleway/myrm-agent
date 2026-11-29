"""Real Chrome MCP E2E: competitor memory import review and preview rendering.

Covers the real-user import path for a Codex export (instructions and settings):
  - User opens /settings/memory and uploads a competitor export .json
  - Frontend POSTs /api/v1/memory/import/dry-run
  - Server maps the instructions and settings into native memory buckets
  - The review dialog opens and renders the mapped source buckets

Codex conversations are not part of this path: they come in through the import dialog's local-sessions tab.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from chrome_mcp.client import ChromeMcpClient, McpPage  # type: ignore[import-not-found]  # noqa: E402

from tests.support.chrome_mcp_e2e import (  # type: ignore[import-not-found]  # noqa: E402
    get_e2e_ui_url,
    open_settings_subroute,
    wait_for_state,
)

_CODEX_EXPORT_FIXTURE = {
    "_source": "codex",
    "codex_instructions": "Run the unit tests before proposing a change to the checkout workflow.",
    "codex_settings": {"model": "gpt-4o"},
}

_CODEX_EXPORT_FIXTURE_JSON_STR = json.dumps(_CODEX_EXPORT_FIXTURE)

_UPLOAD_CODEX_JS = (
    "(async () => {"
    '  const input = document.querySelector(\'input[type="file"][accept*="json"]\');'
    "  if (!input) { return { ok: false, reason: 'file-input-missing' }; }"
    "  const file = new File("
    + "["
    + json.dumps(_CODEX_EXPORT_FIXTURE_JSON_STR)
    + "], 'e2e-codex-memory-export.json', { type: 'application/json' });"
    "  const transfer = new DataTransfer();"
    "  transfer.items.add(file);"
    "  input.files = transfer.files;"
    "  input.dispatchEvent(new Event('input', { bubbles: true }));"
    "  input.dispatchEvent(new Event('change', { bubbles: true }));"
    "  return { ok: true };"
    "})()"
)

_REVIEW_READY_JS = """(() => {
  const text = document.body?.innerText || '';
  const hasDialog = /来源|Source/i.test(text) && /可导入|mapped/i.test(text);
  const hasCodexBucket = /codex/i.test(text);
  return {
    ready: hasDialog && hasCodexBucket,
    hasDialog,
    hasCodexBucket,
    bodySnippet: text.slice(0, 400),
  };
})()"""


def _assert_review_dialog(
    client: ChromeMcpClient,
    page: McpPage,
    timeout_sec: float,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        raw = client.evaluate(page, _REVIEW_READY_JS, timeout_sec=20.0)
        last = raw if isinstance(raw, dict) else {}
        if last.get("ready") is True:
            return last
        time.sleep(0.5)
    raise AssertionError(f"Review dialog did not become ready for codex memory import: {last!r}")


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(180)
def test_competitor_memory_import_chrome_e2e() -> None:
    """Review dialog renders the Codex memory import mapping after a real JSON upload."""
    ui_base = get_e2e_ui_url().rstrip("/")
    page_url = f"{ui_base}/settings/memory"

    with open_settings_subroute(
        "/settings/memory",
        layout_timeout_sec=120.0,
    ) as (client, page):
        memory_ready = wait_for_state(
            client,
            page,
            """(() => {
              const text = document.body?.innerText || '';
              const hasImport = !!document.querySelector('input[type="file"][accept*="json"]');
              return { ready: hasImport && text.length > 0 };
            })()""",
            timeout_sec=90.0,
            page_url=page_url,
            blank_heal_mode="direct",
        )
        assert memory_ready.get("ready") is True, f"MemorySection not ready: {memory_ready!r}"

        upload = client.evaluate(page, _UPLOAD_CODEX_JS, timeout_sec=20.0)
        assert isinstance(upload, dict) and upload.get("ok") is True, f"Upload failed: {upload!r}"

        state = _assert_review_dialog(client, page, timeout_sec=60.0)
        assert state.get("hasCodexBucket") is True, f"codex bucket missing: {state!r}"

        # Close dialog cleanly
        client.evaluate(
            page,
            """(() => {
              const cancel = Array.from(document.querySelectorAll('button')).find(
                b => /取消|Cancel|关闭|Close/i.test(b.textContent || '')
              );
              if (cancel) cancel.click();
            })()""",
            timeout_sec=10.0,
        )
