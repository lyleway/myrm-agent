"""Chrome E2E: the context cost panel of an agent's Built-in Tools dialog, as a user sees it.

The panel tells how much context the switched-on tools take every turn. The server measures it, so every reading is compared with
what ``/user-agents/evaluate-action-space`` answers for the same switches in the same language. What the user sees is checked on a
desktop, a phone and the 320 px reflow width, in the light and the dark theme, in both app languages: the title and the figures in
that language, the rows side by side on a wide screen and stacked on a narrow one, the panel inside its dialog, and text that can be
read against the panel's background. Switching Browser on and Memory off re-measures. A dormant core skill brings a notice with a
cleanup button; the button runs the curator's sweep and the page reports what the sweep did.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.support.chrome_agent_builtin_tools import create_editable_agent, delete_agent, open_builtin_tools_dialog
from tests.support.chrome_app_theme import store_theme, stored_theme
from tests.support.chrome_app_wording import worded
from tests.support.chrome_mcp_e2e import (
    SCREENS,
    Viewport,
    dismiss_blocking_modals,
    emulated_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_mcp_page,
    open_settings_subroute,
    prepare_e2e_ui_session,
    wait_for_state,
)
from tests.support.chrome_page_text import page_text_matches_js
from tests.support.chrome_tool_context_cost import (
    check_panel,
    measured,
    read_panel,
    rows_of,
    set_theme,
    toggle_builtin_tool,
)
from tests.support.context_compaction_e2e import locale_text, read_locale_cookie, set_locale_cookie

# The two tools ``create_editable_agent`` switches on.
_SWITCHED_ON = ["web_search", "memory"]


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
@pytest.mark.parametrize("locale", ["en", "zh"])
@pytest.mark.parametrize(("screen", "viewport"), SCREENS, ids=[name for name, _ in SCREENS])
def test_the_panel_shows_the_servers_figures_in_both_themes(locale: str, screen: str, viewport: Viewport | None) -> None:
    """On this screen and in this language, both themes show the server's own figures, laid out and legible."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    agent_id = create_editable_agent(api_url, "Context cost")
    route = f"/settings/agents?agentId={agent_id}"
    page_url = f"{get_e2e_ui_url().rstrip('/')}{route}"
    priced = measured(api_url, locale, _SWITCHED_ON)
    readings: dict[str, dict[str, object]] = {}
    try:
        with open_settings_subroute(route, layout_timeout_sec=90.0) as (client, page):
            previous_locale, previous_theme = read_locale_cookie(client, page), stored_theme(client, page)
            set_locale_cookie(client, page, locale)
            try:
                pinned: AbstractContextManager[None] = (
                    nullcontext() if viewport is None else emulated_viewport(client, page, viewport, page_url=page_url)
                )
                with pinned:
                    for theme in ("light", "dark"):
                        set_theme(client, page, theme, page_url=page_url)
                        open_builtin_tools_dialog(client, page, page_url=page_url)
                        readings[theme] = read_panel(client, page, page_url=page_url)
            finally:
                set_locale_cookie(client, page, previous_locale)
                store_theme(client, page, previous_theme)
    finally:
        delete_agent(api_url, agent_id)
    for theme, facts in readings.items():
        # The readings are the evidence: ``-rP`` shows them for a passing node, a failure shows them with its message.
        print(
            f"{locale} {screen} {theme}: width={facts['viewportWidth']} columns={facts['columns']} contrast={facts['contrast']}"
        )  # noqa: T201
    for theme, facts in readings.items():
        check_panel(facts, locale=locale, theme=theme, priced=priced)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_switching_browser_on_and_memory_off_re_measures() -> None:
    """The total follows the switches: each change shows what the server measures for the new selection."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    agent_id = create_editable_agent(api_url, "Context cost switches")
    route = f"/settings/agents?agentId={agent_id}"
    page_url = f"{get_e2e_ui_url().rstrip('/')}{route}"
    try:
        with open_settings_subroute(route, layout_timeout_sec=90.0) as (client, page):
            previous_locale, previous_theme = read_locale_cookie(client, page), stored_theme(client, page)
            set_locale_cookie(client, page, "en")
            try:
                set_theme(client, page, "dark", page_url=page_url)
                open_builtin_tools_dialog(client, page, page_url=page_url)
                before = measured(api_url, "en", _SWITCHED_ON)
                facts = read_panel(client, page, page_url=page_url, tokens=sum(before.values()))
                assert rows_of(facts) == before, facts

                with_browser = measured(api_url, "en", [*_SWITCHED_ON, "browser"])
                assert toggle_builtin_tool(client, page, "browser") is True
                facts = read_panel(client, page, page_url=page_url, tokens=sum(with_browser.values()))
                assert rows_of(facts) == with_browser, facts
                assert with_browser["browser"] > 0, with_browser

                without_memory = {tool: tokens for tool, tokens in with_browser.items() if tool != "memory"}
                assert toggle_builtin_tool(client, page, "memory") is False
                facts = read_panel(client, page, page_url=page_url, tokens=sum(without_memory.values()))
                assert rows_of(facts) == without_memory, facts
            finally:
                set_locale_cookie(client, page, previous_locale)
                store_theme(client, page, previous_theme)
    finally:
        delete_agent(api_url, agent_id)


_DORMANT_SKILL = "dormant-probe"

_NOTICE_JS = """(() => {
  const notice = document.querySelector('[data-testid="tool-context-cost-stale"]');
  const button = document.querySelector('[data-testid="tool-context-cost-smart-prune"]');
  return {
    panel: !!document.querySelector('[data-testid="tool-context-cost"]'),
    noticeText: notice ? (notice.textContent || '').trim() : null,
    hasButton: !!button,
    buttonDisabled: button ? button.disabled : null,
  };
})()"""


@contextmanager
def _dormant_core_skill(api_url: str, agent_id: str) -> Iterator[None]:
    """A skill the user's own agent wrote into Myrm's skill folder long ago and never used since; the agent keeps it as core.

    Its usage record says ``stale``, as an earlier sweep leaves it, so the notice shows and the next sweep may archive it. A skill
    adopted from another folder would not do: the sweep leaves what the user installed alone.
    """
    paths = http_json("GET", f"{api_url}/api/v1/skills/local/paths")
    assert isinstance(paths, dict) and paths.get("default_paths"), paths
    skill_dir = Path(str(paths["default_paths"][0])).expanduser() / _DORMANT_SKILL
    assert not skill_dir.exists(), f"{skill_dir} is left over from an earlier run"
    skill_id = ""
    try:
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {_DORMANT_SKILL}\ndescription: A skill nobody has used for over a year.\n---\n# {_DORMANT_SKILL}\n",
            encoding="utf-8",
        )
        long_ago = (datetime.now(UTC) - timedelta(days=400)).isoformat()
        stats = {
            "lifecycle_status": "stale",
            "created_at": long_ago,
            "last_used_at": long_ago,
            "call_count": 2,
            "success_count": 2,
        }
        (skill_dir / ".stats.json").write_text(json.dumps(stats), encoding="utf-8")

        scanned = http_json("POST", f"{api_url}/api/v1/skills/local/scan")
        assert isinstance(scanned, dict), scanned
        found = [item for item in scanned.get("skills") or [] if isinstance(item, dict) and item.get("name") == _DORMANT_SKILL]
        assert found, f"{_DORMANT_SKILL} not found by the local scan: {json.dumps(scanned, ensure_ascii=False)[:500]}"
        skill_id = str(found[0].get("id") or "")
        assert skill_id.startswith("local::"), found
        if skill_id not in _enabled_local_skills(api_url):
            http_json("POST", f"{api_url}/api/v1/skills/local/toggle", body={"skill_id": skill_id})
        assert skill_id in _enabled_local_skills(api_url), "the skill is not switched on"
        bound = http_json(
            "PUT",
            f"{api_url}/api/v1/user-agents/{agent_id}",
            body={"skill_ids": [skill_id], "skill_configs": {skill_id: {"is_core": True}}},
        )
        assert isinstance(bound, dict) and bound.get("success") is not False, bound
        yield
    finally:
        shutil.rmtree(skill_dir, ignore_errors=True)
        if skill_id and skill_id in _enabled_local_skills(api_url):
            http_json("POST", f"{api_url}/api/v1/skills/local/toggle", body={"skill_id": skill_id})


def _latest_sweep(api_url: str) -> dict[str, object] | None:
    """The newest curator sweep on record; ``None`` while there has been none."""
    history = http_json("GET", f"{api_url}/api/v1/skills/curator/history?limit=1")
    assert isinstance(history, list), history
    newest = history[0] if history else None
    assert newest is None or isinstance(newest, dict), history
    return newest


def _sweep_after(api_url: str, previous: dict[str, object] | None, *, timeout_sec: float = 60.0) -> dict[str, object]:
    """The sweep the button started: the first record that is not ``previous``."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        latest = _latest_sweep(api_url)
        if latest is not None and latest != previous:
            return latest
        time.sleep(0.5)
    pytest.fail(f"the button started no sweep within {timeout_sec:.0f}s; the newest on record is {previous}")


def _enabled_local_skills(api_url: str) -> list[str]:
    config = http_json("GET", f"{api_url}/api/v1/skills/config")
    assert isinstance(config, dict), config
    enabled = config.get("enabled_local_skill_ids")
    assert isinstance(enabled, list), config
    return [str(skill_id) for skill_id in enabled]


# The chat page's composer loads the user's local skills into the app, as it does for everyone who opens Settings from a chat.
_LOCAL_SKILLS_LOADED_JS = """(() => ({
  ready: performance.getEntriesByType('resource').some((entry) => entry.name.includes('/api/v1/skills/local/scan')),
}))()"""

_SKILLS_CARD_SHOWS_JS = """((name) => ({
  ready: (document.querySelector('[data-testid="agent-config-card-skills"]')?.textContent || '').includes(name),
}))"""


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_dormant_core_skill_brings_the_cleanup_button_and_it_runs_the_sweep() -> None:
    """The notice counts the dormant core skill; the button runs the curator's sweep and the page reports its outcome.

    The sweep goes over every local skill of the runtime and the skill is switched on for it, so the node has a backend of its own.
    """
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    agent_id = create_editable_agent(api_url, "Context cost dormant")
    ui_url = get_e2e_ui_url().rstrip("/")
    route = f"/settings/agents?agentId={agent_id}"
    page_url = f"{ui_url}{route}"
    try:
        with _dormant_core_skill(api_url, agent_id), open_mcp_page(f"{ui_url}/", timeout_ms=120_000) as (client, page):
            dismiss_blocking_modals(client, page, recover_url=f"{ui_url}/")
            wait_for_state(client, page, _LOCAL_SKILLS_LOADED_JS, timeout_sec=240.0)
            # Settings is reached from the chat inside the running app, so the loaded skills stay in it.
            client.evaluate(
                page,
                f"(() => {{ window.history.pushState({{}}, '', {json.dumps(route)}); window.dispatchEvent(new PopStateEvent('popstate')); return {{ ok: true }}; }})()",
                timeout_sec=10.0,
            )
            open_builtin_tools_dialog(client, page, page_url=page_url)
            wait_for_state(
                client, page, f"({_SKILLS_CARD_SHOWS_JS})({json.dumps(_DORMANT_SKILL)})", timeout_sec=60.0, page_url=page_url
            )
            shown = wait_for_state(
                client,
                page,
                f"(() => {{ const s = {_NOTICE_JS}; return {{ ...s, ready: s.panel && s.hasButton }}; }})()",
                timeout_sec=60.0,
                page_url=page_url,
            )
            lang = str(client.evaluate(page, "(() => document.documentElement.lang)()", timeout_sec=10.0))[:2]
            cost = ("agent", "configEditor", "contextCost")
            sentence = worded(locale_text(lang, *cost, "staleSkillsNotice"), count=1)
            label = locale_text(lang, *cost, "smartPrune")
            notice = str(shown["noticeText"])
            assert notice.startswith(sentence) and notice.endswith(label), f"{lang}: {notice!r} is not {sentence!r} + {label!r}"
            assert shown["buttonDisabled"] is False, shown

            # The page's report of a sweep is a toast that goes by, so watching starts before the press.
            report = locale_text(lang, "agent", "configPanel", "contextCost", "smartPruneSuccess")
            report_pattern = r"(\d+)".join(re.escape(part) for part in re.split(r"\{\w+\}", report))
            client.evaluate(page, page_text_matches_js(report_pattern), timeout_sec=10.0)
            previous_sweep = _latest_sweep(api_url)
            press = "document.querySelector('[data-testid=\"tool-context-cost-smart-prune\"]').click(); return { ok: true }"
            assert client.evaluate(page, f"(() => {{ {press}; }})()", timeout_sec=10.0) == {"ok": True}

            sweep = _sweep_after(api_url, previous_sweep)
            assert sweep.get("trigger") == "manual", sweep
            told = wait_for_state(client, page, page_text_matches_js(report_pattern), timeout_sec=60.0, page_url=page_url)
            numbers = re.search(report_pattern, str(told["text"]))
            assert numbers is not None, told
            assert (int(numbers[1]), int(numbers[2])) == (sweep.get("stale_count"), sweep.get("archived_count")), (told, sweep)
            print(f"E2E_DORMANT_SWEEP {lang}: toast={told['text']!r} sweep={sweep}")  # noqa: T201
            # The agent still binds the skill, and a sweep never archives a skill an agent binds, so what is read is the button
            # coming back to rest, not the notice going.
            settled = wait_for_state(
                client,
                page,
                f"(() => {{ const s = {_NOTICE_JS}; return {{ ...s, ready: s.panel && s.buttonDisabled === false }}; }})()",
                timeout_sec=60.0,
                page_url=page_url,
            )
            assert settled["hasButton"] is True, settled
    finally:
        delete_agent(api_url, agent_id)
