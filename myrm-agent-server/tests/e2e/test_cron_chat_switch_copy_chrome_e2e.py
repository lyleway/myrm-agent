"""Chrome E2E: the wording the app shows for the chat switch of scheduled tasks, in both languages.

"Scheduled Tasks (Chat)" is a built-in tool of the agent: when it is on, the agent has the cron tool from its first turn; when it is off,
the agent has none and jobs are created in Settings. Two places tell the user so: the hint under the title of Settings > Scheduled Tasks,
and the description on the card in the Built-in Tools dialog of the agent editor. A unit test keeps the old "loaded on demand" promise out
of the locale files; these nodes read what the browser shows, so a key that never reaches the screen (wrong namespace, the key path shown
instead, another text standing in for the card's description) cannot pass. One node per place, language and screen (``SCREENS``:
desktop, a 390 px phone and a 320 px one, where the sentence must wrap inside its box instead of running out of it). The card clamps
every description to one line, so its full sentence is page text and the eye sees only its first words; the card nodes pin the sentence
and the card's fit, not how much of the sentence the clamp leaves visible.

Both nodes switch the language cookie of the browser profile, which every page of the profile shares, so they run on a private backend
and hand the cookie back as they found it.
"""

from __future__ import annotations

import json
from contextlib import nullcontext

import pytest

from tests.support.chrome_agent_builtin_tools import create_editable_agent, delete_agent, open_builtin_tools_dialog
from tests.support.chrome_mcp_e2e import (
    SCREENS,
    Viewport,
    dismiss_blocking_modals,
    emulated_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_settings_subroute,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)
from tests.support.context_compaction_e2e import ensure_locale, locale_text, read_locale_cookie, set_locale_cookie

_SCREENS = [pytest.param(size, id=name) for name, size in SCREENS]
_SETTINGS_HINT_PATH = ("cron", "agentChatHint")
_CARD_DESCRIPTION_PATH = ("agent", "configPanel", "builtinToolDescs", "cron")

# Whether an element sits inside the screen's width, inside the nearest ancestor that clips or scrolls its content, and holds its
# text without a sideways scroll of its own.
_FIT_JS = """(el) => {
  const box = el.getBoundingClientRect();
  let holder = el.parentElement;
  while (holder && getComputedStyle(holder).overflowX === 'visible') holder = holder.parentElement;
  const clip = holder ? holder.getBoundingClientRect() : null;
  return {
    insideScreen: box.left >= 0 && box.right <= window.innerWidth,
    insideHolder: clip === null || (box.left >= clip.left - 1 && box.right <= clip.right + 1),
    overflowsSideways: el.scrollWidth > el.clientWidth + 1,
    box: { left: Math.round(box.left), right: Math.round(box.right), width: Math.round(box.width) },
    holder: clip ? { left: Math.round(clip.left), right: Math.round(clip.right), tag: holder.tagName, cls: String(holder.className).slice(0, 80) } : null,
    screen: window.innerWidth,
  };
}"""

# The hint is a paragraph of its own: it counts only when a paragraph says exactly the shipped sentence.
_SETTINGS_HINT_JS = """((expected) => {
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const fit = __FIT__;
  const hint = Array.from(document.querySelectorAll('p')).find((p) => norm(p.textContent) === norm(expected));
  return {
    ready: !!hint,
    fit: hint ? fit(hint) : null,
    lang: document.documentElement.lang,
    paragraphs: Array.from(document.querySelectorAll('p')).map((p) => norm(p.textContent)).filter((text) => text.length > 30).slice(0, 8),
  };
})""".replace("__FIT__", _FIT_JS)

# The card carries its tool's name and description, so the shipped sentence must sit inside its text.
_CARD_DESCRIPTION_JS = """((expected) => {
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const fit = __FIT__;
  const card = document.querySelector('[data-testid="builtin-cron"]');
  const text = card ? norm(card.textContent) : '';
  return { ready: text.includes(norm(expected)), fit: card ? fit(card) : null, lang: document.documentElement.lang, card: text };
})""".replace("__FIT__", _FIT_JS)


def _assert_fits(state: dict[str, object], what: str) -> None:
    """``what`` sits inside the screen's width and the box that holds it, and needs no sideways scroll."""
    fit = state.get("fit")
    assert isinstance(fit, dict), state
    print(f"[cron-copy-e2e] {what} fit: {fit}")
    assert fit["insideScreen"] is True, f"{what} runs off the screen: {fit}"
    assert fit["insideHolder"] is True, f"{what} sticks out of the box that holds it: {fit}"
    assert fit["overflowsSideways"] is False, f"{what} needs a sideways scroll: {fit}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("viewport", _SCREENS)
@pytest.mark.parametrize("locale", ["en", "zh"])
def test_cron_settings_hint_shows_the_shipped_wording(locale: str, viewport: Viewport | None) -> None:
    """Settings > Scheduled Tasks: the hint under the title is the sentence the locale file ships for this language."""
    page_url = f"{get_e2e_ui_url().rstrip('/')}/settings/cron"
    prepare_e2e_ui_session(get_e2e_api_url())
    warm_ui_route("/settings/cron")
    with open_settings_subroute("/settings/cron", warm=False) as (client, page):
        profile_locale = read_locale_cookie(client, page)
        try:
            with emulated_viewport(client, page, viewport, page_url=page_url) if viewport else nullcontext():
                ensure_locale(client, page, locale, page_url=page_url)
                dismiss_blocking_modals(client, page)
                expected = locale_text(locale, *_SETTINGS_HINT_PATH)
                # Times out with the paragraphs the page showed instead of the hint.
                shown = wait_for_state(
                    client, page, f"({_SETTINGS_HINT_JS})({json.dumps(expected)})", timeout_sec=60.0, page_url=page_url
                )
                _assert_fits(shown, "the hint")
        finally:
            set_locale_cookie(client, page, profile_locale)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("viewport", _SCREENS)
@pytest.mark.parametrize("locale", ["en", "zh"])
def test_builtin_tools_cron_card_shows_the_shipped_wording(locale: str, viewport: Viewport | None) -> None:
    """Agent editor > Built-in Tools: the Scheduled Tasks (Chat) card describes itself with the sentence the locale file ships."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    agent_id = create_editable_agent(api_url, "Cron copy E2E")
    agent_subroute = f"/settings/agents?agentId={agent_id}#loadout"
    page_url = f"{get_e2e_ui_url().rstrip('/')}{agent_subroute}"
    try:
        with open_settings_subroute(agent_subroute, layout_timeout_sec=90.0) as (client, page):
            profile_locale = read_locale_cookie(client, page)
            try:
                with emulated_viewport(client, page, viewport, page_url=page_url) if viewport else nullcontext():
                    ensure_locale(client, page, locale, page_url=page_url)
                    open_builtin_tools_dialog(client, page, page_url=page_url)
                    expected = locale_text(locale, *_CARD_DESCRIPTION_PATH)
                    # Times out with the text the card showed instead of the description.
                    shown = wait_for_state(
                        client, page, f"({_CARD_DESCRIPTION_JS})({json.dumps(expected)})", timeout_sec=30.0, page_url=page_url
                    )
                    _assert_fits(shown, "the card")
            finally:
                set_locale_cookie(client, page, profile_locale)
    finally:
        delete_agent(api_url, agent_id)
