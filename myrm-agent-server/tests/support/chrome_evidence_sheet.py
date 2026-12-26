"""The evidence sheet of a chat reply, probed in Chrome: the button's count, the page sections of the sheet, and its source cards.

[INPUT]
- tests.support.chrome_mcp_e2e::ChromeMcpClient, McpPage, wait_for_state (POS: the page driver and its wait)

[OUTPUT]
- check_evidence_sheet(): opens the reply's evidence sheet once no dialog is open and asserts what the button and the sheet draw

[POS]
Server pytest-only helper for the chat E2E tests that read the evidence of a reply.
"""

from __future__ import annotations

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, wait_for_state

_NO_DIALOG_JS = """(() => ({ ready: !document.querySelector('[role="dialog"]') }))()"""

_OPEN_EVIDENCE_JS = """(() => {
  const button = document.querySelector('[data-testid="memory-citations-button"]');
  if (!button) return { ok: false, err: 'evidence-button-missing' };
  button.click();
  return { ok: true };
})()"""

# Read once the sheet is open: the button's count, the page sections the sheet groups wiki pages into, and its `[n]` cards.
_EVIDENCE_SHEET_JS = """(() => {
  const dialog = document.querySelector('[role="dialog"]');
  const cards = dialog ? [...dialog.querySelectorAll('span')].filter((s) => /^\\[\\d+\\]$/.test(s.textContent.trim())) : [];
  const pages = dialog ? dialog.querySelectorAll('[data-testid="evidence-page"]').length : 0;
  const button = document.querySelector('[data-testid="memory-citations-button"]');
  return {
    ready: cards.length > 0,
    cardCount: cards.length,
    pageCount: pages,
    buttonCount: Number(button?.dataset.evidenceCount ?? -1),
  };
})()"""


def check_evidence_sheet(client: ChromeMcpClient, page: McpPage, *, pages: int, source_count: int, timeout_sec: float) -> None:
    """Open the reply's evidence sheet once no dialog is open: the button and the sheet count `pages`, and the sheet has a card per source."""
    wait_for_state(client, page, _NO_DIALOG_JS, timeout_sec=timeout_sec)
    opened = client.evaluate(page, _OPEN_EVIDENCE_JS, timeout_sec=15.0)
    assert isinstance(opened, dict) and opened.get("ok") is True, f"the message has no evidence button: {opened}"
    sheet = wait_for_state(client, page, _EVIDENCE_SHEET_JS, timeout_sec=timeout_sec)
    assert sheet["buttonCount"] == pages, f"the evidence button counts {sheet['buttonCount']}, expected {pages}: {sheet}"
    assert sheet["pageCount"] == pages, f"the sheet has {sheet['pageCount']} page sections, expected {pages}: {sheet}"
    assert sheet["cardCount"] == source_count, f"the evidence sheet shows {sheet['cardCount']} cards for {source_count} sources"
