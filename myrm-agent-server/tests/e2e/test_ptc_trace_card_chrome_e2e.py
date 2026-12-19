"""Chrome LIVE E2E: the approval card of a script that calls an MCP server's tools says what it calls before anyone approves.

Real business flow, no API shortcut for the decision:

    user sends a message -> the model runs a script with the bash tool, and the agent holds the books server only as functions of
    a script -> the run parks behind the approval card -> the card folds what the script calls into one line, which flags the
    payment -> the user opens the list: the payment first, then the other tools by name, each with its server and call count
    -> the user rejects -> none of the three tools the script calls ever ran.

Only the model is scripted: the script reads a note, writes a note and pays an invoice, in that order, so a card that lists the
payment first is sorting by risk, not echoing the script. The browser, the server, the agent, the script reader and the MCP server
are real. Each node shows the card on one screen in one language, in the light and the dark theme: the line and the list in that
language, inside the dialog's scrolling area that clips it, nothing cut off or scrolling sideways, both decision buttons inside
that area, and every text readable against its background.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_ptc_trace_card_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

import pytest

from tests.support.chrome_app_theme import store_theme, stored_theme
from tests.support.chrome_mcp_e2e import SCREENS, ChromeMcpClient, McpPage, Viewport, emulated_viewport
from tests.support.chrome_ptc_trace_card import check_card, describe_card, read_card, run_card_turn, script_model
from tests.support.chrome_skill_hooks_approval import reject_cards_until_reply, wait_for_approval_card
from tests.support.chrome_skill_hooks_live_e2e import DONE_TOKEN, SkillChat
from tests.support.context_compaction_e2e import read_locale_cookie, set_locale_cookie
from tests.support.e2e_runtime_guard import E2EResourceLedger

_THEMES = ("light", "dark")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("locale", ["en", "zh"])
@pytest.mark.parametrize(("screen", "viewport"), SCREENS, ids=[name for name, _ in SCREENS])
def test_the_script_card_folds_what_the_script_calls_and_lists_the_riskiest_first(
    locale: str, screen: str, viewport: Viewport | None, tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    """On this screen and in this language, both themes show the folded line and the list, and a rejected script runs nothing."""
    readings: dict[str, tuple[dict[str, object], dict[str, object]]] = {}

    def watch(client: ChromeMcpClient, page: McpPage, probe: SkillChat, chat_url: str) -> None:
        wait_for_approval_card(client, page)
        previous_locale, previous_theme = read_locale_cookie(client, page), stored_theme(client, page)
        set_locale_cookie(client, page, locale)
        try:
            pinned: AbstractContextManager[None] = (
                nullcontext() if viewport is None else emulated_viewport(client, page, viewport, page_url=chat_url)
            )
            with pinned:
                for theme in _THEMES:
                    store_theme(client, page, theme)
                    readings[theme] = read_card(client, page, probe, chat_url)
        finally:
            set_locale_cookie(client, page, previous_locale)
            store_theme(client, page, previous_theme)
        reject_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0)

    with script_model():
        card = run_card_turn(tmp_path, e2e_resource_ledger, "ptccard", watch)

    for theme, (folded, listed) in readings.items():
        # The readings are the evidence: ``-rP`` shows them for a passing node, a failure shows them with its message.
        print(f"E2E_PTC_CARD {locale} {screen} {theme}: {describe_card(folded, listed)}")  # noqa: T201
    assert sorted(readings) == sorted(_THEMES), f"the card was not read in both themes: {sorted(readings)}"
    for theme, (folded, listed) in readings.items():
        check_card(folded, listed, locale=locale, theme=theme)
    assert card.calls_made == [], f"a tool of the rejected script ran: {card.calls_made}"
