"""READ lane Chrome E2E: Discover install → catalog enable (SAL SSOT)."""

from __future__ import annotations

import time
import urllib.parse

import pytest

from tests.support.chrome_mcp_e2e import (
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_skills_discover import (
    DISCOVER_TAB_READY_JS,
    INSTALL_DONE_JS,
    click_install_js,
    open_skills_settings_read_page,
    results_ready_js,
    search_js,
)

_MIRROR_PANEL_READY_JS = """(() => {
  const mirrorPanel = Array.from(document.querySelectorAll('.rounded-md.border')).find((panel) =>
    /Skill market mirror|技能市场镜像/i.test(panel.textContent || ''),
  );
  const combobox = mirrorPanel?.querySelector('button[role="combobox"]');
  return {
    ready: !!mirrorPanel && !!combobox,
    hasMirrorPanel: !!mirrorPanel,
    hasCombobox: !!combobox,
  };
})()"""


_OPEN_MIRROR_SELECT_JS = """(() => {
  const mirrorPanel = Array.from(document.querySelectorAll('.rounded-md.border')).find((panel) =>
    /Skill market mirror|技能市场镜像/i.test(panel.textContent || ''),
  );
  const trigger = mirrorPanel?.querySelector('button[role="combobox"]');
  if (!trigger) {
    return { ok: false, reason: 'combobox-missing' };
  }
  trigger.click();
  return { ok: true };
})()"""


_SELECT_CN_MIRROR_JS = """(() => {
  const option = Array.from(document.querySelectorAll('[role="option"]')).find((el) =>
    /China|中国|iFlytek|讯飞/i.test(el.textContent || ''),
  );
  if (!option) {
    return { ok: false, reason: 'cn-option-missing' };
  }
  option.click();
  return { ok: true };
})()"""


_MIRROR_SAVED_TOAST_JS = """(() => {
  const bodyText = document.body?.innerText || '';
  return {
    ready: /Mirror settings saved|镜像设置已保存/i.test(bodyText),
  };
})()"""


_SELECT_CUSTOM_MIRROR_JS = """(() => {
  const option = Array.from(document.querySelectorAll('[role="option"]')).find((el) =>
    /Custom|自定义/i.test(el.textContent || ''),
  );
  if (!option) {
    return { ok: false, reason: 'custom-option-missing' };
  }
  option.click();
  return { ok: true };
})()"""


def _get_object(url: str) -> dict[str, object]:
    """GET `url` and return its JSON object; the skills and agent APIs answer with objects."""
    payload = http_json("GET", url)
    assert isinstance(payload, dict), payload
    return payload


def _string_list(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _wait_registry_url(api_url: str, expected_url: str, *, timeout_sec: float = 60.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        last = _get_object(f"{api_url}/api/v1/skills/config")
        if last.get("clawhub_registry_url") == expected_url:
            return last
        time.sleep(1.0)
    pytest.fail(f"Timed out waiting for clawhub_registry_url={expected_url!r}; last={last!r}")


_CUSTOM_INPUT_READY_JS = """(() => {
  const mirrorPanel = Array.from(document.querySelectorAll('.rounded-md.border')).find((panel) =>
    /Skill market mirror|技能市场镜像/i.test(panel.textContent || ''),
  );
  const input = mirrorPanel?.querySelector('input');
  const saveBtn = Array.from(mirrorPanel?.querySelectorAll('button') || []).find((btn) =>
    /^(Save|保存)$/i.test((btn.textContent || '').trim()),
  );
  return { ready: !!input && !!saveBtn, hasInput: !!input, hasSave: !!saveBtn };
})()"""


_FOCUS_CUSTOM_MIRROR_INPUT_JS = """(() => {
  const mirrorPanel = Array.from(document.querySelectorAll('.rounded-md.border')).find((panel) =>
    /Skill market mirror|技能市场镜像/i.test(panel.textContent || ''),
  );
  const input = mirrorPanel?.querySelector('input');
  if (!input) {
    return { ok: false, reason: 'input-missing' };
  }
  input.focus();
  input.click();
  return { ok: true, focused: document.activeElement === input };
})()"""


_CLICK_CUSTOM_MIRROR_SAVE_JS = """(() => {
  const mirrorPanel = Array.from(document.querySelectorAll('.rounded-md.border')).find((panel) =>
    /Skill market mirror|技能市场镜像/i.test(panel.textContent || ''),
  );
  const saveBtn = Array.from(mirrorPanel?.querySelectorAll('button') || []).find((btn) =>
    /^(Save|保存)$/i.test((btn.textContent || '').trim()),
  );
  if (!saveBtn || saveBtn.disabled) {
    return { ok: false, reason: 'save-disabled-or-missing', disabled: !!saveBtn?.disabled };
  }
  saveBtn.click();
  return { ok: true };
})()"""


def _find_prebuilt_target(api_url: str) -> tuple[str, str, str]:
    """Return (search_query, skill_id, skill_name) for a prebuilt skill."""
    for query in ("systematic", "code review", "debugging"):
        encoded = urllib.parse.quote(query)
        search = _get_object(f"{api_url}/api/v1/skills/discovery/search?q={encoded}&limit=30")
        results = search.get("results")
        if not isinstance(results, list):
            continue
        for item in results:
            if not isinstance(item, dict) or item.get("source") != "prebuilt":
                continue
            skill_id = str(item.get("id") or "")
            skill_name = str(item.get("name") or skill_id)
            if skill_id:
                return query, skill_id, skill_name

    pytest.fail("No prebuilt skill found in discovery search for SAL Discover E2E")


def _disable_prebuilt_for_install(api_url: str, skill_id: str) -> list[str]:
    """Remove skill_id from catalog enable list so UI install can re-enable it."""
    config = _get_object(f"{api_url}/api/v1/skills/config")
    enabled = _string_list(config.get("enabled_prebuilt_ids"))
    if skill_id not in enabled:
        return enabled
    updated = [item for item in enabled if item != skill_id]
    http_json(
        "PUT",
        f"{api_url}/api/v1/skills/config",
        {"enabled_prebuilt_ids": updated},
    )
    return enabled


def _get_agent_skill_ids(api_url: str) -> list[str] | None:
    agent = _get_object(f"{api_url}/api/v1/user-agents/builtin-general")
    data = agent.get("data") if isinstance(agent.get("data"), dict) else agent
    if not isinstance(data, dict):
        return None
    skill_ids = data.get("skill_ids")
    if skill_ids is None:
        return None
    if isinstance(skill_ids, list):
        return [str(item) for item in skill_ids]
    return None


def _assert_agent_skill_ids_unchanged(api_url: str, prior: list[str] | None) -> None:
    current = _get_agent_skill_ids(api_url)
    assert current == prior, f"Discover install must not mutate agent.skill_ids; prior={prior!r} current={current!r}"


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(180)
def test_discover_prebuilt_install_enables_catalog_without_agent_allowlist() -> None:
    """Discover prebuilt install enables catalog; empty agent.skill_ids stays unchanged."""
    api_url = get_e2e_api_url()

    search_query, skill_id, skill_name = _find_prebuilt_target(api_url)
    prior_enabled = _disable_prebuilt_for_install(api_url, skill_id)
    prior_agent_skill_ids = _get_agent_skill_ids(api_url)

    prepare_e2e_ui_session(api_url)
    warm_ui_route("/settings/skills")

    try:
        with open_skills_settings_read_page() as (client, page):
            wait_for_state(client, page, DISCOVER_TAB_READY_JS, timeout_sec=90.0)

            submitted = client.evaluate(
                page,
                search_js(search_query),
                timeout_sec=15.0,
            )
            assert isinstance(submitted, dict)
            assert submitted.get("ok") is True, submitted

            card_marker = skill_name if skill_name.strip() else skill_id
            wait_for_state(
                client,
                page,
                results_ready_js(card_marker),
                timeout_sec=90.0,
                page_url=f"{get_e2e_ui_url().rstrip('/')}/settings/skills",
            )

            clicked = client.evaluate(
                page,
                click_install_js(card_marker),
                timeout_sec=15.0,
            )
            assert isinstance(clicked, dict)
            assert clicked.get("ok") is True, clicked

            install_deadline = time.monotonic() + 90.0
            toast_state: dict[str, object] = {"ready": False}
            while time.monotonic() < install_deadline:
                raw_toast = client.evaluate(page, INSTALL_DONE_JS, timeout_sec=15.0)
                toast_state = raw_toast if isinstance(raw_toast, dict) else {"ready": False}
                if toast_state.get("ready") is True:
                    break
                enabled_check = _get_object(f"{api_url}/api/v1/skills/config")
                if skill_id in set(_string_list(enabled_check.get("enabled_prebuilt_ids"))):
                    toast_state = {"ready": True, "via": "api-catalog"}
                    break
                time.sleep(1.0)
            assert toast_state.get("ready") is True, toast_state
    finally:
        config_check = _get_object(f"{api_url}/api/v1/skills/config")
        enabled_now = set(_string_list(config_check.get("enabled_prebuilt_ids")))
        if skill_id not in enabled_now:
            http_json(
                "PUT",
                f"{api_url}/api/v1/skills/config",
                {"enabled_prebuilt_ids": prior_enabled},
            )

    config_after = _get_object(f"{api_url}/api/v1/skills/config")
    enabled_after = set(_string_list(config_after.get("enabled_prebuilt_ids")))
    assert skill_id in enabled_after, f"Expected {skill_id} enabled; got {enabled_after!r}"
    _assert_agent_skill_ids_unchanged(api_url, prior_agent_skill_ids)


def _restore_registry_url(api_url: str, prior_registry_url: str) -> None:
    http_json(
        "PUT",
        f"{api_url}/api/v1/skills/config",
        {"clawhub_registry_url": prior_registry_url or ""},
    )


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(120)
def test_discover_cn_mirror_select_save_via_ui() -> None:
    """Discover settings: CN mirror select persists via API."""
    api_url = get_e2e_api_url()

    probe = _get_object(f"{api_url}/api/v1/skills/discovery/registry-probe?mirror=cn")
    assert probe.get("reachable") is True, probe

    prior_config = _get_object(f"{api_url}/api/v1/skills/config")
    prior_registry_url = str(prior_config.get("clawhub_registry_url") or "")

    prepare_e2e_ui_session(api_url)
    warm_ui_route("/settings/skills")

    try:
        with open_skills_settings_read_page() as (client, page):
            wait_for_state(client, page, _MIRROR_PANEL_READY_JS, timeout_sec=60.0)
            opened = client.evaluate(page, _OPEN_MIRROR_SELECT_JS, timeout_sec=15.0)
            assert isinstance(opened, dict) and opened.get("ok") is True, opened
            selected = client.evaluate(page, _SELECT_CN_MIRROR_JS, timeout_sec=15.0)
            assert isinstance(selected, dict) and selected.get("ok") is True, selected
            mirror_toast = wait_for_state(client, page, _MIRROR_SAVED_TOAST_JS, timeout_sec=60.0)
            assert mirror_toast.get("ready") is True, mirror_toast
            mirror_config = _get_object(f"{api_url}/api/v1/skills/config")
            assert mirror_config.get("clawhub_registry_url") == "https://skill.xfyun.cn"
    finally:
        _restore_registry_url(api_url, prior_registry_url)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(120)
def test_discover_custom_mirror_url_save_via_ui() -> None:
    """Discover settings: Custom URL input + Save persists normalized registry URL."""
    api_url = get_e2e_api_url()

    prior_config = _get_object(f"{api_url}/api/v1/skills/config")
    prior_registry_url = str(prior_config.get("clawhub_registry_url") or "")

    prepare_e2e_ui_session(api_url)
    warm_ui_route("/settings/skills")

    custom_url = "https://clawhub.ai"
    expected_custom_stored = ""

    try:
        with open_skills_settings_read_page() as (client, page):
            wait_for_state(client, page, _MIRROR_PANEL_READY_JS, timeout_sec=60.0)
            opened = client.evaluate(page, _OPEN_MIRROR_SELECT_JS, timeout_sec=15.0)
            assert isinstance(opened, dict) and opened.get("ok") is True, opened
            picked_custom = client.evaluate(page, _SELECT_CUSTOM_MIRROR_JS, timeout_sec=15.0)
            assert isinstance(picked_custom, dict) and picked_custom.get("ok") is True, picked_custom
            wait_for_state(client, page, _CUSTOM_INPUT_READY_JS, timeout_sec=30.0)
            focused = client.evaluate(page, _FOCUS_CUSTOM_MIRROR_INPUT_JS, timeout_sec=15.0)
            assert isinstance(focused, dict) and focused.get("ok") is True, focused
            client.type_text(page, custom_url)
            save_ready = wait_for_state(
                client,
                page,
                """(() => {
  const mirrorPanel = Array.from(document.querySelectorAll('.rounded-md.border')).find((panel) =>
    /Skill market mirror|技能市场镜像/i.test(panel.textContent || ''),
  );
  const saveBtn = Array.from(mirrorPanel?.querySelectorAll('button') || []).find((btn) =>
    /^(Save|保存)$/i.test((btn.textContent || '').trim()),
  );
  return { ready: !!saveBtn && !saveBtn.disabled };
})()""",
                timeout_sec=15.0,
            )
            assert save_ready.get("ready") is True, save_ready
            clicked_save = client.evaluate(page, _CLICK_CUSTOM_MIRROR_SAVE_JS, timeout_sec=15.0)
            assert isinstance(clicked_save, dict) and clicked_save.get("ok") is True, clicked_save
            custom_config = _wait_registry_url(api_url, expected_custom_stored, timeout_sec=60.0)
            assert custom_config.get("clawhub_registry_url") == expected_custom_stored
    finally:
        _restore_registry_url(api_url, prior_registry_url)
