"""Chrome E2E: the recommended-skills shelf of the Discover tab, as a user meets it.

Real Chrome against the live backend, nothing mocked. The shelf is what the Discover tab shows while its search box is
empty: the curated third-party skills of ``assets/recommended_skills.yaml``, each labelled third-party, with its licence
and an Install button. One scenario per node:

  1. the tab opens on the shelf and every card shows what the API sends (name, licence, third-party label, Install);
  2. a search replaces the shelf with its results and an emptied search box brings the shelf back;
  3. installing from the shelf (network: GitHub at the pinned commit) leaves the skill installed with the pinned commit
     recorded in its ``origin.json``; the skill is removed again afterwards.

Every selector matches both interface languages.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from app.core.skills.marketplace.recommended import load_recommended_skills
from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_skills_discover import (
    DISCOVER_TAB_READY_JS,
    click_install_js,
    open_skills_settings_read_page,
    results_ready_js,
    search_js,
)

_SETTINGS_URL_PATH = "/settings/skills"

# The cards are the ones the Discover tab draws for every result; the heading is the shelf's own.
_SHELF_JS = """(() => {
  const names = __NAMES__;
  const heading = Array.from(document.querySelectorAll('h3')).find((el) =>
    /Recommended skills|精选推荐/.test(el.textContent || ''),
  );
  const cards = Array.from(document.querySelectorAll('.rounded-lg.border.bg-card'));
  const facts = names.map((name) => {
    const card = cards.find((el) => (el.textContent || '').includes(name));
    if (!card) return { name, found: false };
    const text = card.textContent || '';
    const buttons = Array.from(card.querySelectorAll('button')).map((btn) => (btn.textContent || '').trim());
    return {
      name,
      found: true,
      license: /License: |许可证：/.test(text) ? text.match(/(?:License: |许可证：)([A-Za-z0-9.+-]+)/)?.[1] ?? '' : '',
      thirdParty: /Third-party, not officially maintained|第三方，非官方维护/.test(text),
      action: buttons.some((label) => /^(Install|Installed!?|安装|已安装！?)$/.test(label)),
      fits: card.scrollWidth <= card.clientWidth + 1,
    };
  });
  return {
    ready: !!heading && facts.every((fact) => fact.found),
    heading: !!heading,
    facts,
    pageFits: document.documentElement.scrollWidth <= window.innerWidth + 1,
  };
})()"""

_SHELF_HEADING_GONE_JS = """(() => {
  const heading = Array.from(document.querySelectorAll('h3')).find((el) =>
    /Recommended skills|精选推荐/.test(el.textContent || ''),
  );
  const searching = !!document.querySelector('input[placeholder*="Search skills"], input[placeholder*="搜索技能"]')
    ?.parentElement?.querySelector('.animate-spin');
  return { ready: !heading && !searching, heading: !!heading, searching };
})()"""

_CARD_INSTALLED_JS = """(() => {
  const name = __NAME__;
  const card = Array.from(document.querySelectorAll('.rounded-lg.border.bg-card')).find((el) =>
    (el.textContent || '').includes(name),
  );
  const labels = Array.from(card?.querySelectorAll('button') ?? []).map((btn) => (btn.textContent || '').trim());
  return { ready: labels.some((label) => /^(Installed!|已安装！)$/.test(label)), labels };
})()"""


def _shelf_js(names: list[str]) -> str:
    return _SHELF_JS.replace("__NAMES__", json.dumps(names))


def _get_object(url: str) -> dict[str, object]:
    payload = http_json("GET", url)
    assert isinstance(payload, dict), payload
    return payload


def _shelf_names(api_url: str) -> list[dict[str, object]]:
    """What the API recommends: the contract the cards have to show."""
    shelf = _get_object(f"{api_url}/api/v1/skills/discovery/recommended")
    entries = shelf.get("results")
    assert isinstance(entries, list) and entries, f"the shelf is empty: {shelf!r}"
    return [entry for entry in entries if isinstance(entry, dict)]


def _wait_for_shelf(client: ChromeMcpClient, page: McpPage, names: list[str]) -> dict[str, object]:
    wait_for_state(client, page, DISCOVER_TAB_READY_JS, timeout_sec=90.0)
    return wait_for_state(
        client,
        page,
        _shelf_js(names),
        timeout_sec=60.0,
        page_url=f"{get_e2e_ui_url().rstrip('/')}{_SETTINGS_URL_PATH}",
    )


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(300)
def test_discover_tab_opens_on_the_recommended_shelf() -> None:
    api_url = get_e2e_api_url()
    entries = _shelf_names(api_url)
    names = [str(entry["name"]) for entry in entries]
    licenses = {str(entry["name"]): str(entry.get("license") or "") for entry in entries}

    prepare_e2e_ui_session(api_url)
    warm_ui_route(_SETTINGS_URL_PATH)

    with open_skills_settings_read_page() as (client, page):
        state = _wait_for_shelf(client, page, names)

    facts = state["facts"]
    assert isinstance(facts, list)
    for fact in facts:
        assert isinstance(fact, dict)
        name = str(fact["name"])
        assert fact["license"] == licenses[name], fact
        assert fact["thirdParty"] is True, fact
        assert fact["action"] is True, fact
        assert fact["fits"] is True, fact
    assert state["pageFits"] is True, state


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="READ", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(300)
def test_a_search_replaces_the_shelf_and_an_emptied_box_brings_it_back() -> None:
    api_url = get_e2e_api_url()
    names = [str(entry["name"]) for entry in _shelf_names(api_url)]
    query = "systematic"
    search = _get_object(f"{api_url}/api/v1/skills/discovery/search?q={query}&limit=30")
    found = search.get("results")
    assert isinstance(found, list) and found, f"the search for {query!r} returns nothing: {search!r}"
    first_hit = str(found[0]["name"])

    prepare_e2e_ui_session(api_url)
    warm_ui_route(_SETTINGS_URL_PATH)
    page_url = f"{get_e2e_ui_url().rstrip('/')}{_SETTINGS_URL_PATH}"

    with open_skills_settings_read_page() as (client, page):
        _wait_for_shelf(client, page, names)

        submitted = client.evaluate(page, search_js(query), timeout_sec=15.0)
        assert isinstance(submitted, dict) and submitted.get("ok") is True, submitted
        wait_for_state(client, page, results_ready_js(first_hit), timeout_sec=90.0, page_url=page_url)
        replaced = wait_for_state(client, page, _SHELF_HEADING_GONE_JS, timeout_sec=30.0, page_url=page_url)
        assert replaced["heading"] is False, replaced

        cleared = client.evaluate(page, search_js(""), timeout_sec=15.0)
        assert isinstance(cleared, dict) and cleared.get("ok") is True, cleared
        _wait_for_shelf(client, page, names)


def _installed_skill(api_url: str, name: str) -> dict[str, object] | None:
    listing = _get_object(f"{api_url}/api/v1/skills/")
    skills = listing.get("skills")
    assert isinstance(skills, list), listing
    return next((skill for skill in skills if isinstance(skill, dict) and skill.get("name") == name), None)


def _uninstall(api_url: str, skill_id: str) -> None:
    http_json("POST", f"{api_url}/api/v1/skills/discovery/uninstall", {"skill_id": skill_id, "force": True})


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_installing_from_the_shelf_records_the_pinned_commit() -> None:
    api_url = get_e2e_api_url()
    entry = next(skill for skill in load_recommended_skills() if skill.name == "emil-design-eng")
    names = [str(shelf_entry["name"]) for shelf_entry in _shelf_names(api_url)]

    stale = _installed_skill(api_url, entry.name)
    if stale is not None:
        _uninstall(api_url, str(stale["id"]))

    prepare_e2e_ui_session(api_url)
    warm_ui_route(_SETTINGS_URL_PATH)
    page_url = f"{get_e2e_ui_url().rstrip('/')}{_SETTINGS_URL_PATH}"

    installed: dict[str, object] | None = None
    try:
        with open_skills_settings_read_page() as (client, page):
            _wait_for_shelf(client, page, names)
            clicked = client.evaluate(page, click_install_js(entry.name), timeout_sec=15.0)
            assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked

            wait_for_state(
                client,
                page,
                _CARD_INSTALLED_JS.replace("__NAME__", json.dumps(entry.name)),
                timeout_sec=240.0,
                page_url=page_url,
            )

        deadline = time.monotonic() + 30.0
        while installed is None and time.monotonic() < deadline:
            installed = _installed_skill(api_url, entry.name)
            if installed is None:
                time.sleep(1.0)
        assert installed is not None, f"{entry.name} is not in the skill list after the card said Installed"

        origin = json.loads((Path(str(installed["storage_path"])) / "origin.json").read_text(encoding="utf-8"))
        assert origin["commit_sha"] == entry.commit, origin
        assert origin["repository"] == entry.repository, origin
    finally:
        leftover = installed or _installed_skill(api_url, entry.name)
        if leftover is not None:
            _uninstall(api_url, str(leftover["id"]))
