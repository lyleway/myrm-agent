"""Chrome E2E: WikiMarkdownEditor real-user loop on the live stack.

Seed a compound concept, open Settings → Wiki → Concepts → edit, then drive the
split-pane editor like a real user:
  - Monaco source loads (lazy @monaco-editor/react) in the app's own theme, and
    follows a runtime light/dark switch
  - typing into Monaco updates the live markdown preview (MarkdownContent)
  - saving persists through the real apply-wiki endpoint (read back over HTTP)

No LLM is involved. Clicks are dispatched DOM events and text goes in through the
Monaco editor API (the E2E harness has no OS-level input), against the real app
and backend, no unit mocks.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta

import pytest

_LIB = os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "dev", "lib")
if _LIB not in sys.path:
    sys.path.insert(0, os.path.normpath(_LIB))

from tests.support.chrome_mcp_e2e import (  # noqa: E402
    dismiss_blocking_modals,
    ensure_desktop_viewport,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_wiki_settings_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)


def _seed_compound_chat(api_url: str) -> tuple[str, str]:
    """Seed a minimal user+assistant chat pair; return (chat_id, assistant_id)."""
    chat_id = f"e2e-editor-chat-{uuid.uuid4().hex[:12]}"
    user_id = f"e2e-editor-user-{uuid.uuid4().hex[:8]}"
    assistant_id = f"e2e-editor-asst-{uuid.uuid4().hex[:8]}"
    created_at = datetime.now(UTC).replace(microsecond=0)
    http_json(
        "POST",
        f"{api_url.rstrip('/')}/api/v1/chats/",
        {
            "chat_id": chat_id,
            "title": f"CI chat {chat_id}",
            "action_mode": "agent",
            "is_incognito": False,
            "messages": [
                {
                    "messageId": user_id,
                    "chatId": chat_id,
                    "role": "user",
                    "content": "Explain the markdown preview contract.",
                    "createdAt": created_at.isoformat(),
                },
                {
                    "messageId": assistant_id,
                    "chatId": chat_id,
                    "role": "assistant",
                    "content": "Markdown preview must stay in sync with the source.",
                    "createdAt": (created_at + timedelta(seconds=1)).isoformat(),
                },
            ],
        },
    )
    return chat_id, assistant_id


def _seed_editor_concept(api_url: str) -> str:
    """Publish a concept with provenance; return its concept path."""
    chat_id, assistant_id = _seed_compound_chat(api_url)
    concept_name = f"ChatCompounds/2026-08/editor-{uuid.uuid4().hex[:8]}"
    compound = http_json(
        "POST",
        f"{api_url.rstrip('/')}/api/v1/wiki/compound",
        {
            "concept_name": concept_name,
            "source_chat": chat_id,
            "source_message": assistant_id,
        },
    )
    assert isinstance(compound, dict) and compound.get("success") is True, compound
    pending_edit_id = compound.get("pending_edit_id")
    assert isinstance(pending_edit_id, int) and pending_edit_id > 0
    approved = http_json(
        "POST",
        f"{api_url.rstrip('/')}/api/v1/wiki/pending/{pending_edit_id}/approve",
        {},
    )
    assert isinstance(approved, dict) and approved.get("success") is True, approved
    return concept_name


_DISMISS_MIGRATION_JS = """(() => {
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
  } catch (err) {
    return { ok: false, err: String(err) };
  }
  return { ok: true };
})()"""


def _concepts_tab_present_js() -> str:
    return """(() => {
      const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
      const tabs = [...(shell?.querySelectorAll('[role="tab"]') ?? [])].map(
        (el) => (el.textContent || '').trim(),
      );
      return {
        ready: tabs.some((t) => /词条管理|Concepts/.test(t)),
        tabs,
      };
    })()"""


def _click_concepts_tab_js() -> str:
    return """(() => {
      const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
      const tab = shell && [...shell.querySelectorAll('[role="tab"]')].find(
        (el) => /词条管理|Concepts/.test((el.textContent || '').trim()),
      );
      if (!tab) return { ok: false, reason: 'no-tab' };
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        tab.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
      }
      return { ok: true, active: tab.getAttribute('data-state') === 'active' };
    })()"""


def _concepts_active_state() -> str:
    return """(() => {
      const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
      const tab = shell && [...shell.querySelectorAll('[role="tab"]')].find(
        (el) => /词条管理|Concepts/.test((el.textContent || '').trim()),
      );
      const active = tab?.getAttribute('data-state') === 'active';
      const treeItems = document.querySelectorAll('[role="treeitem"]').length;
      return { ready: active && treeItems > 0, active, treeItems };
    })()"""


def _detail_edit_ready_js() -> str:
    return """(() => {
      const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
      const testidBtn = shell?.querySelector('[data-testid="wiki-concept-edit-btn"]');
      const textBtn = [...(shell?.querySelectorAll('button') ?? [])].find(
        (el) => (el.textContent || '').trim() === '编辑'
          || (el.textContent || '').trim() === 'Edit',
      );
      return { ready: !!(testidBtn || textBtn) };
    })()"""


def _click_edit_js() -> str:
    return """(() => {
      const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
      const btn = shell?.querySelector('[data-testid="wiki-concept-edit-btn"]')
        || [...(shell?.querySelectorAll('button') ?? [])].find(
          (el) => (el.textContent || '').trim() === '编辑'
            || (el.textContent || '').trim() === 'Edit',
        );
      if (!btn) return { ok: false, reason: 'no-edit-btn' };
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        btn.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
      }
      try { btn.click(); } catch (_) {}
      return { ok: true };
    })()"""


def _monaco_ready_js() -> str:
    return """(() => {
      const editor = document.querySelector('.monaco-editor');
      const textarea = editor?.querySelector('textarea');
      const loader = document.querySelector('.monaco-editor .loading');
      const spin = document.querySelector('.animate-spin');
      const preview = document.querySelector('[data-testid="wiki-markdown-preview"]');
      const ed = window.__wikiMarkdownEditor || window.monaco?.editor?.getEditors?.()[0];
      return {
        ready: !!editor && !!textarea && !loader && !!ed,
        hasEditor: !!editor,
        hasTextarea: !!textarea,
        hasLoader: !!loader,
        hasSpin: !!spin,
        hasPreview: !!preview,
        hasEditorInstance: !!ed,
        windowMonaco: typeof window.monaco,
        windowWikiEditor: typeof window.__wikiMarkdownEditor,
      };
    })()"""


# Monaco's built-in `vs-dark` / `vs` editor backgrounds; the app picks one from its theme.
_MONACO_BACKGROUND = {"dark": "rgb(30, 30, 30)", "light": "rgb(255, 255, 254)"}


def _app_theme_js() -> str:
    return """(() => ({
      theme: document.documentElement.classList.contains('dark') ? 'dark' : 'light',
    }))()"""


def _monaco_follows_theme_js(theme: str) -> str:
    # `ready` only when the html class and the editor background both show `theme`.
    return f"""(() => {{
      const bg = document.querySelector('.monaco-editor .monaco-editor-background');
      const color = bg ? getComputedStyle(bg).backgroundColor : null;
      const appTheme = document.documentElement.classList.contains('dark') ? 'dark' : 'light';
      return {{
        ready: appTheme === {theme!r} && color === {_MONACO_BACKGROUND[theme]!r},
        appTheme,
        color,
      }};
    }})()"""


def _switch_app_theme_js(theme: str) -> str:
    # The theme provider applies a `storage` event for its own key to its state (the same
    # path as a theme change made in another tab); nothing is written to storage.
    return f"""(() => {{
      window.dispatchEvent(new StorageEvent('storage', {{ key: 'theme', newValue: {theme!r} }}));
      return {{ ok: true }};
    }})()"""


def _monaco_type_js(text: str) -> str:
    # Monaco ignores synthetic DOM events / execCommand on its hidden textarea.
    # Drive the editor instance directly via executeEdits (fires onDidChangeContent,
    # which @monaco-editor/react surfaces as onChange → the live preview updates).
    return """(() => {
      const ed = window.__wikiMarkdownEditor || window.monaco?.editor?.getEditors?.()[0];
      if (!ed) return { ok: false, reason: 'no-editor-instance' };
      if (!window.__wikiMarkdownEditor) {
        window.__wikiMarkdownEditor = ed;
      }
      const model = ed.getModel();
      if (!model) return { ok: false, reason: 'no-model' };
      const lineCount = model.getLineCount();
      const lastLine = model.getLineMaxColumn(lineCount);
      ed.executeEdits('e2e', [{
        range: { startLineNumber: lineCount, startColumn: lastLine,
                 endLineNumber: lineCount, endColumn: lastLine },
        text: __TEXT__,
        forceMoveMarkers: true,
      }]);
      return { ok: true };
    })()""".replace("__TEXT__", json.dumps(text))


def _click_save_js() -> str:
    return """(() => {
      const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
      const btn = shell?.querySelector('[data-testid="wiki-concept-save-btn"]')
        || [...(shell?.querySelectorAll('button') ?? [])].find(
          (el) => (el.textContent || '').trim() === '保存'
            || (el.textContent || '').trim() === 'Save',
        );
      if (!btn) return { ok: false, reason: 'no-save-btn' };
      // One click only: a second click re-sends the same `if_match` hash and the
      // backend answers 409 because the first save already changed the page.
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        btn.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
      }
      return { ok: true };
    })()"""


def _edit_btn_gone_js() -> str:
    # After a successful save the panel leaves edit mode and the Edit button returns.
    return """(() => {
      const shell = document.querySelector('[data-testid="wiki-settings-shell"]');
      const editBtn = shell?.querySelector('[data-testid="wiki-concept-edit-btn"]')
        || [...(shell?.querySelectorAll('button') ?? [])].find(
          (el) => (el.textContent || '').trim() === '编辑'
            || (el.textContent || '').trim() === 'Edit',
        );
      const saveBtn = shell?.querySelector('[data-testid="wiki-concept-save-btn"]')
        || [...(shell?.querySelectorAll('button') ?? [])].find(
          (el) => (el.textContent || '').trim() === '保存'
            || (el.textContent || '').trim() === 'Save',
        );
      return { ready: !!editBtn && !saveBtn };
    })()"""


def _preview_contains_js(text: str) -> str:
    return f"""(() => {{
      const pane = document.querySelector('[data-testid="wiki-markdown-preview"]');
      const prose = pane?.querySelector('.prose');
      if (!prose) return {{ ready: false, text: '' }};
      const body = prose.textContent || '';
      return {{ ready: body.includes({text!r}), text: body.slice(-120) }};
    }})()"""


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_wiki_markdown_editor_live_preview_loop() -> None:
    """Monaco source input must live-update the split-pane markdown preview."""
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)

    concept_name = _seed_editor_concept(api_url)

    warm_ui_route("/settings/wiki")
    wiki_page_url = f"{ui_url.rstrip('/')}/settings/wiki?conceptPath={urllib.parse.quote(concept_name, safe='')}"

    with open_wiki_settings_mcp_page(
        wiki_page_url,
        timeout_ms=120_000,
        request_timeout_sec=180.0,
    ) as (client, page):
        client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
        dismiss_blocking_modals(client, page, recover_url=wiki_page_url)
        ensure_desktop_viewport(client, page)

        # Wait for the Concepts tab to mount, then click it (Radix Tabs needs
        # the full pointer sequence under real-browser hydration).
        wait_for_state(client, page, _concepts_tab_present_js(), timeout_sec=60.0)
        clicked_tab = client.evaluate(page, _click_concepts_tab_js(), timeout_sec=15.0)
        assert isinstance(clicked_tab, dict) and clicked_tab.get("ok") is True, clicked_tab

        # Concepts tab active + concept tree mounted.
        concepts = wait_for_state(client, page, _concepts_active_state(), timeout_sec=60.0)
        assert isinstance(concepts, dict) and concepts.get("ready") is True, concepts

        # Detail panel edit button ready (deep-link selects the concept).
        edit_ready = wait_for_state(client, page, _detail_edit_ready_js(), timeout_sec=60.0)
        assert edit_ready.get("ready") is True, edit_ready

        clicked = client.evaluate(page, _click_edit_js(), timeout_sec=15.0)
        assert isinstance(clicked, dict) and clicked.get("ok") is True, clicked

        # Monaco lazy-loads; wait for the editor + its hidden textarea.
        monaco = wait_for_state(client, page, _monaco_ready_js(), timeout_sec=60.0)
        assert isinstance(monaco, dict) and monaco.get("ready") is True, monaco

        # One page-wide Monaco theme, chosen by the app theme and following a switch.
        initial = client.evaluate(page, _app_theme_js(), timeout_sec=15.0)
        assert isinstance(initial, dict) and initial.get("theme") in _MONACO_BACKGROUND, initial
        app_theme = str(initial["theme"])
        other_theme = "light" if app_theme == "dark" else "dark"
        shown = app_theme
        for theme in (app_theme, other_theme, app_theme):
            if theme != shown:
                client.evaluate(page, _switch_app_theme_js(theme), timeout_sec=15.0)
                shown = theme
            followed = wait_for_state(client, page, _monaco_follows_theme_js(theme), timeout_sec=30.0)
            assert isinstance(followed, dict) and followed.get("ready") is True, (theme, followed)

        focused = client.evaluate(page, _monaco_type_js("LIVE PREVIEW CHECK"), timeout_sec=15.0)
        assert isinstance(focused, dict) and focused.get("ok") is True, focused

        # Preview (MarkdownContent `.prose`) reflects the typed text after
        # useDeferredValue settles.
        preview = wait_for_state(
            client,
            page,
            _preview_contains_js("LIVE PREVIEW CHECK"),
            timeout_sec=30.0,
        )
        assert isinstance(preview, dict) and preview.get("ready") is True, preview

        # Save the edit through the real apply-wiki endpoint; the panel must
        # leave edit mode (Edit button returns, Save button disappears).
        saved = client.evaluate(page, _click_save_js(), timeout_sec=15.0)
        assert isinstance(saved, dict) and saved.get("ok") is True, saved
        saved_state = wait_for_state(client, page, _edit_btn_gone_js(), timeout_sec=30.0)
        assert isinstance(saved_state, dict) and saved_state.get("ready") is True, saved_state

        persisted = http_json(
            "GET",
            f"{api_url.rstrip('/')}/api/v1/wiki/concepts/{urllib.parse.quote(concept_name, safe='/')}",
        )
        assert isinstance(persisted, dict), persisted
        assert "LIVE PREVIEW CHECK" in str(persisted.get("content")), persisted.get("content")
