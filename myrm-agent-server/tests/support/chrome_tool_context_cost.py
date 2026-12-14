"""Chrome helpers for the context cost panel of the Built-in Tools dialog: what the server prices, what the panel shows, and the checks a user's eyes make.

[INPUT]
- tests.support.chrome_app_theme (POS: the theme as the app's switch stores it)
- tests.support.chrome_mcp_e2e::(http_json, reload_mcp_page, wait_for_state) (POS: effect-guarded API calls, reload, state polling)
- tests.support.chrome_page_contrast (POS: the text contrast a page paints)
- tests.support.context_compaction_e2e::locale_text (POS: the wording a locale file ships)

[OUTPUT]
- measured / figure: the server's figures for a selection, and how the panel writes a token count in a language
- set_theme: store a theme as the theme switch does and reload into it
- read_panel / toggle_builtin_tool: the panel's readings once it shows a measurement; a card switched as a click does
- check_panel: title, figures, rows, bar, layout and text contrast of one reading

[POS]
The panel is ``ToolContextCostMeter``: ``[data-testid="tool-context-cost"]`` with a title, total, bar, rows (``data-row-id``,
``data-tokens``), note, and the dormant skill notice with its prune button (``tool-context-cost-stale``, ``-smart-prune``).
"""

from __future__ import annotations

import json

from tests.support.chrome_app_theme import store_theme, theme_applied_js
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, http_json, reload_mcp_page, wait_for_state
from tests.support.chrome_page_contrast import CONTRAST_OF_JS, assert_legible
from tests.support.context_compaction_e2e import locale_text

# The rows sit in a grid that is two columns from the ``sm`` breakpoint (640 px) up and one below it.
_WIDE_FROM_PX = 640

_PANEL_JS = r"""(() => {
  const meter = document.querySelector('[data-testid="tool-context-cost"]');
  if (!meter) return { ready: false, reason: 'panel_missing' };
  if (meter.getAttribute('data-state') !== 'ready') return { ready: false, reason: 'measuring' };
  const dialog = meter.closest('[role="dialog"]');
  if (!dialog) return { ready: false, reason: 'panel_outside_dialog' };
  const part = (id) => meter.querySelector(`[data-testid="${id}"]`);
  const rect = (el) => el.getBoundingClientRect();
  const round1 = (value) => Math.round(value * 10) / 10;

  const contrastOf = __CONTRAST_OF__;

  const rows = Array.from(meter.querySelectorAll('[data-testid="tool-context-cost-row"]'));
  const first = rows[0] || null;
  const bar = part('tool-context-cost-bar');
  const segments = Array.from(bar.children).map((segment) => rect(segment).width);
  const labels = rows.map((row) => row.children[0].lastElementChild);
  const read = {
    title: part('tool-context-cost-title'),
    total: part('tool-context-cost-total'),
    label: labels[0] || null,
    figure: first ? first.children[1] : null,
    note: part('tool-context-cost-note'),
  };
  const contrast = {};
  for (const [name, el] of Object.entries(read)) if (el) contrast[name] = contrastOf(el);
  const box = rect(meter);
  const frame = rect(dialog);
  return {
    ready: true,
    lang: document.documentElement.lang,
    dark: document.documentElement.classList.contains('dark'),
    viewportWidth: window.innerWidth,
    title: (read.title.textContent || '').trim(),
    totalText: (read.total.textContent || '').trim(),
    totalTokens: Number(read.total.getAttribute('data-tokens')),
    note: (read.note.textContent || '').trim(),
    rows: rows.map((row) => ({
      id: row.getAttribute('data-row-id'),
      tokens: Number(row.getAttribute('data-tokens')),
      label: (row.children[0].textContent || '').trim(),
      figure: (row.children[1].textContent || '').trim(),
    })),
    columns: first ? getComputedStyle(first.parentElement).gridTemplateColumns.split(' ').length : 0,
    segmentCount: segments.length,
    segmentSum: round1(segments.reduce((sum, width) => sum + width, 0)),
    barWidth: round1(rect(bar).width),
    insideDialog: box.left >= frame.left - 0.5 && box.right <= frame.right + 0.5,
    dialogOnScreen: frame.left >= -0.5 && frame.right <= window.innerWidth + 0.5,
    sidewaysScroll: dialog.scrollWidth > dialog.clientWidth + 1,
    clipped: labels.filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => (el.textContent || '').trim()),
    contrast,
  };
})()""".replace("__CONTRAST_OF__", CONTRAST_OF_JS)

_TOGGLE_JS = """((id) => {
  const card = document.querySelector(`[data-testid="builtin-${id}"]`);
  if (!card) return { clicked: false };
  const was = card.getAttribute('aria-checked');
  card.click();
  return { clicked: true, was };
})"""

_CHECKED_JS = """((id, checked) => ({
  ready: document.querySelector(`[data-testid="builtin-${id}"]`)?.getAttribute('aria-checked') === checked,
}))"""


def measured(api_url: str, locale: str, tools: list[str]) -> dict[str, int]:
    """What the server prices ``tools`` at in ``locale``: the figures the panel must show."""
    answer = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents/evaluate-action-space",
        {"skill_ids": [], "skill_configs": {}, "mcp_servers": [], "enabled_builtin_tools": tools, "locale": locale},
    )
    assert isinstance(answer, dict), answer
    data = answer.get("data")
    assert isinstance(data, dict), answer
    costs = data.get("tool_costs")
    assert isinstance(costs, list) and costs, answer
    return {str(cost["id"]): int(cost["tokens"]) for cost in costs}


def figure(locale: str, tokens: int) -> str:
    """How the panel writes ``tokens``."""
    return locale_text(locale, "agent", "configEditor", "contextCost", "tokens").replace("{tokens, number}", f"{tokens:,}")


def set_theme(client: ChromeMcpClient, page: McpPage, theme: str, *, page_url: str) -> None:
    """Store ``theme`` as the theme switch does, then reload so the app starts in it."""
    store_theme(client, page, theme)
    reload_mcp_page(client, page, target_url=page_url, timeout_ms=90_000)
    wait_for_state(client, page, theme_applied_js(theme), timeout_sec=60.0, page_url=page_url)


def read_panel(client: ChromeMcpClient, page: McpPage, *, page_url: str, tokens: int | None = None) -> dict[str, object]:
    """The panel's readings once it shows a measurement (one that totals ``tokens``, when given)."""
    until = "" if tokens is None else f" && facts.totalTokens === {tokens}"
    expression = f"(() => {{ const facts = {_PANEL_JS}; return {{ ...facts, ready: facts.ready{until} }}; }})()"
    return wait_for_state(client, page, expression, timeout_sec=120.0, page_url=page_url)


def toggle_builtin_tool(client: ChromeMcpClient, page: McpPage, tool_id: str) -> bool:
    """Click the card of ``tool_id`` in the open dialog and wait for the card to flip; whether the tool is now switched on."""
    clicked = client.evaluate(page, f"({_TOGGLE_JS})({json.dumps(tool_id)})", timeout_sec=10.0)
    assert isinstance(clicked, dict) and clicked.get("clicked") is True, f"card builtin-{tool_id} not found: {clicked}"
    now = "false" if clicked.get("was") == "true" else "true"
    wait_for_state(client, page, f"({_CHECKED_JS})({json.dumps(tool_id)}, {json.dumps(now)})", timeout_sec=15.0)
    return now == "true"


def rows_of(facts: dict[str, object]) -> dict[str, int]:
    """Row id to tokens, as the panel lists them."""
    rows = facts["rows"]
    assert isinstance(rows, list), facts
    return {str(row["id"]): int(row["tokens"]) for row in rows}


def check_panel(facts: dict[str, object], *, locale: str, theme: str, priced: dict[str, int]) -> None:
    """What the user sees equals what the server measured, in the app language, laid out and legible."""
    width = int(str(facts["viewportWidth"]))
    where = f"{locale}, {theme}, {width}px"
    assert str(facts["lang"]).startswith(locale), f"{where}: the page is in {facts['lang']!r}"
    assert facts["dark"] is (theme == "dark"), f"{where}: the theme is not applied"
    assert facts["title"] == locale_text(locale, "agent", "configEditor", "contextCost", "title"), where
    assert facts["note"] == locale_text(locale, "agent", "configEditor", "contextCost", "baselineNote"), where

    rows = facts["rows"]
    assert isinstance(rows, list)
    assert rows_of(facts) == priced, f"{where}: rows differ from the server's figures: {rows}"
    assert [row["tokens"] for row in rows] == sorted(priced.values(), reverse=True), f"{where}: rows are not heaviest first"
    for row in rows:
        assert row["label"] == locale_text(locale, "agent", "configPanel", "builtinToolNames", str(row["id"])), f"{where}: {row}"
        assert row["figure"] == figure(locale, int(row["tokens"])), f"{where}: {row}"
    total = sum(priced.values())
    assert facts["totalTokens"] == total and facts["totalText"] == figure(locale, total), f"{where}: total {facts['totalText']!r}"

    assert facts["segmentCount"] == len(priced), f"{where}: one bar segment per row"
    assert abs(float(str(facts["segmentSum"])) - float(str(facts["barWidth"]))) <= 1.5, (
        f"{where}: segments do not fill the bar: {facts}"
    )
    assert facts["columns"] == (2 if width >= _WIDE_FROM_PX else 1), f"{where}: rows in {facts['columns']} column(s)"
    assert facts["insideDialog"] is True and facts["dialogOnScreen"] is True, (
        f"{where}: the panel leaves its dialog or the screen"
    )
    assert facts["sidewaysScroll"] is False, f"{where}: the dialog scrolls sideways"
    assert facts["clipped"] == [], f"{where}: row labels cut off: {facts['clipped']}"
    assert_legible(facts["contrast"], where=where)
