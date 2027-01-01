"""Real Chrome MCP E2E for memory settings opt-in and unified evidence UI."""

from __future__ import annotations

import json
import time

import pytest

from tests.support.chrome_mcp_e2e import (
    dismiss_blocking_modals,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_for_react_e2e_bridge,
    wait_for_state,
    warm_ui_route,
)
from tests.support.chrome_memory_settings_e2e import (
    ENABLE_MEMORY_JS,
    SETTINGS_SHELL_READY_JS,
    conversation_search_toggle_js,
)

_CHAT_ID = "e2e-memory-citations-ui"

_DISMISS_MIGRATION_JS = """(() => {
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
  } catch (err) {
    return { ok: false, err: String(err) };
  }
  return { ok: true };
})()"""

_SCROLL_MESSAGES_JS = """(() => {
  const scrollEl = document.querySelector('.overflow-y-auto');
  if (scrollEl) {
    scrollEl.scrollTop = scrollEl.scrollHeight;
  }
  window.scrollTo(0, document.body.scrollHeight);
  return { ok: true };
})()"""

# The chat id is unknown to the server, so the page's own load ends in not-found after its retries. Injecting before that
# settles lets the late not-found replace the chat UI with the error view, so the fixture waits for the settle first.
_CHAT_LOAD_SETTLED_JS = f"""(() => {{
  const state = window.__myrmChatStore?.getState?.();
  const settled =
    state?.chatId === {json.dumps(_CHAT_ID)} &&
    state.loading !== true &&
    (state.isMessagesLoaded === true || state.notFound === true || state.loadError === true);
  return {{ ready: settled === true }};
}})()"""

_INJECT_EVIDENCE_MESSAGE_JS = f"""(() => {{
  const chatStore = window.__myrmChatStore;
  if (!chatStore?.getState || !chatStore.setState) {{
    return {{ ok: false, err: 'chat-store-missing' }};
  }}
  const chatId = {json.dumps(_CHAT_ID)};
  const message = {{
    messageId: 'e2e-memory-citations-assistant',
    chatId,
    createdAt: new Date(),
    content: 'The brand primary color is blue.',
    role: 'assistant',
    citedMemoryRefs: [
      {{
        id: 'mem-e2e-brand-color',
        content: 'Brand primary color: blue',
        type: 'semantic',
      }},
    ],
    sources: [
      {{
        index: 1,
        type: 'conversation_history',
        title: 'Prior design chat',
        summary: 'We agreed on blue as the brand color last week.',
      }},
    ],
  }};
  chatStore.setState({{
    chatId,
    messages: [message],
    loading: false,
    isMessagesLoaded: true,
    messageAppeared: true,
    notFound: false,
    loadError: false,
  }});
  return {{ ok: true, chatId, path: location.pathname, messageCount: 1 }};
}})()"""

_ASSISTANT_MESSAGE_READY_JS = """(() => {
  const assistant = document.querySelector('[data-test-id="assistant-message"]');
  const domMessage = document.querySelector('[data-message-id="e2e-memory-citations-assistant"]');
  return {
    ready: Boolean(assistant) && Boolean(domMessage),
    hasAssistantShell: Boolean(assistant),
    hasDomMessage: Boolean(domMessage),
  };
})()"""

_ENSURE_INJECT_AND_OPEN_SHEET_JS = """(() => {
  const chatStore = window.__myrmChatStore;
  if (!chatStore?.getState || !chatStore.setState) {
    return { ready: false, err: 'chat-store-missing' };
  }
  const state = chatStore.getState();
  const hasInjected = (state.messages || []).some(
    (m) => m?.messageId === 'e2e-memory-citations-assistant',
  );
  if (!hasInjected) {
    const chatId = 'e2e-memory-citations-ui';
    chatStore.setState({
      chatId,
      messages: [{
        messageId: 'e2e-memory-citations-assistant',
        chatId,
        createdAt: new Date(),
        content: 'The brand primary color is blue.',
        role: 'assistant',
        citedMemoryRefs: [{
          id: 'mem-e2e-brand-color',
          content: 'Brand primary color: blue',
          type: 'semantic',
        }],
        sources: [{
          index: 1,
          type: 'conversation_history',
          title: 'Prior design chat',
          summary: 'We agreed on blue as the brand color last week.',
        }],
      }],
      loading: false,
      isMessagesLoaded: true,
      messageAppeared: true,
      notFound: false,
      loadError: false,
    });
  }

  const findEvidenceBtn = () => {
    const testIdBtn = document.querySelector('[data-testid="memory-citations-button"]');
    if (testIdBtn) {
      return testIdBtn;
    }
    return Array.from(document.querySelectorAll('button')).find((btn) => {
      const label = (btn.textContent || '').trim();
      const aria = btn.getAttribute('aria-label') || '';
      return /依据\\s*\\d+|Evidence\\s*\\d+/i.test(label) ||
        /sources and memories|依据与记忆|条依据/i.test(aria);
    });
  };

  let evidenceBtn = findEvidenceBtn();
  if (!evidenceBtn) {
    const allBtns = Array.from(document.querySelectorAll('button')).map((b) => ({
      txt: (b.textContent || '').trim().slice(0, 40),
      aria: b.getAttribute('aria-label'),
      testid: b.getAttribute('data-testid'),
    }));
    return { ready: false, err: 'evidence-button-missing', reinjected: !hasInjected, buttons: allBtns.slice(0, 15) };
  }

  const dialogOpen = () => {
    const dialog = document.querySelector('[role="dialog"]');
    if (!dialog) {
      return null;
    }
    const text = dialog.innerText || '';
    const copyBtns = Array.from(dialog.querySelectorAll('button')).filter((b) => {
      const aria = b.getAttribute('aria-label') || '';
      const title = b.getAttribute('title') || '';
      return /Markdown/i.test(aria) || /Markdown/i.test(title);
    });
    return {
      hasTitle: /Sources & Memories|依据与记忆/.test(text),
      hasMemories: /Memories|记忆/.test(text),
      hasSources: /Other sources|其他来源/.test(text),
      hasMemoryBody: /Brand primary color/i.test(text),
      hasHistoryBody: /Prior design chat/i.test(text),
      hasCopyMarkdown: copyBtns.length > 0,
      copyBtnCount: copyBtns.length,
      sample: text.slice(0, 400),
    };
  };

  let sheet = dialogOpen();
  if (sheet) {
    return {
      ready:
        sheet.hasTitle &&
        sheet.hasMemories &&
        sheet.hasSources &&
        sheet.hasMemoryBody &&
        sheet.hasHistoryBody &&
        sheet.hasCopyMarkdown &&
        sheet.copyBtnCount >= 2,
      ...sheet,
      clicked: true,
      reinjected: !hasInjected,
      label: evidenceBtn.textContent?.trim() || null,
    };
  }

  const now = Date.now();
  const lastClick = Number(evidenceBtn.dataset.lastClickTime || '0');
  if (now - lastClick > 500) {
    evidenceBtn.dataset.lastClickTime = String(now);
    evidenceBtn.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    evidenceBtn.dispatchEvent(new PointerEvent('pointerup', { bubbles: true }));
    evidenceBtn.click();
  }

  return { ready: false, err: 'dialog-missing', clicked: true, label: evidenceBtn.textContent?.trim() };
})()"""


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.timeout(240)
def test_memory_settings_conversation_search_toggle() -> None:
    warm_ui_route("/settings/memory")
    ui_base = get_e2e_ui_url()
    with open_mcp_page(ui_base, timeout_ms=90_000) as (client, page):
        client.navigate(page, f"{ui_base}/settings/memory", timeout_ms=90_000)
        shell = wait_for_state(client, page, SETTINGS_SHELL_READY_JS, timeout_sec=90.0)
        assert shell.get("ready") is True, shell

        memory_on = client.evaluate(page, ENABLE_MEMORY_JS, timeout_sec=15.0)
        assert isinstance(memory_on, dict) and memory_on.get("ok") is True, memory_on
        time.sleep(1.0)

        toggled: dict[str, object] = {}
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            raw = client.evaluate(
                page,
                conversation_search_toggle_js(target_checked=True),
                timeout_sec=10.0,
            )
            toggled = raw if isinstance(raw, dict) else {"value": raw}
            if toggled.get("ok") is True:
                break
            time.sleep(0.5)
        assert toggled.get("ok") is True, json.dumps(toggled, ensure_ascii=False)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="STANDARD",
    private_reason="live_shpoib",
)
@pytest.mark.timeout(240)
def test_memory_citations_evidence_button_opens_unified_sheet() -> None:
    api_url = get_e2e_api_url()
    ui_url = get_e2e_ui_url()
    prepare_e2e_ui_session(api_url)

    warm_ui_route("/")
    chat_url = f"{ui_url}/{_CHAT_ID}"
    with open_mcp_page(chat_url, request_timeout_sec=300.0) as (client, page):
        client.evaluate(page, _DISMISS_MIGRATION_JS, timeout_sec=15.0)
        wait_for_react_e2e_bridge(client, page, timeout_sec=90.0, page_url=chat_url)
        wait_for_state(client, page, _CHAT_LOAD_SETTLED_JS, timeout_sec=60.0)

        injected = client.evaluate(page, _INJECT_EVIDENCE_MESSAGE_JS, timeout_sec=15.0)
        assert isinstance(injected, dict), injected
        assert injected.get("ok") is True, json.dumps(injected, ensure_ascii=False)

        client.evaluate(page, _SCROLL_MESSAGES_JS, timeout_sec=10.0)

        message_ready = wait_for_state(
            client,
            page,
            _ASSISTANT_MESSAGE_READY_JS,
            timeout_sec=60.0,
            page_url=chat_url,
        )
        assert message_ready.get("ready") is True, message_ready

        # Do NOT pass page_url here: wait_for_state heal/reload would wipe injected store.
        sheet = wait_for_state(
            client,
            page,
            _ENSURE_INJECT_AND_OPEN_SHEET_JS,
            timeout_sec=45.0,
        )
        assert sheet.get("ready") is True, sheet


_NAVIGATE_RECALL_TAB_AND_VERIFY_EXTERNAL_SYNC_CARD_JS = """(() => {
  const currentText = document.body?.innerText || '';
  const currentButtons = Array.from(document.querySelectorAll('button'));

  // Find recall tab trigger (by testid or text)
  const recallTabBtn =
    document.querySelector('[data-testid="memory-tab-recall"]') ||
    currentButtons.find((btn) => /会话召回|Conversation Recall|召回|Recall/i.test(btn.textContent || ''));
  if (!recallTabBtn) {
    return { ready: false, err: 'recall-tab-not-found', buttons: currentButtons.map(b => b.textContent?.trim()).slice(0, 15) };
  }

  // Check card existence via testid or text
  const cardElem = document.querySelector('[data-testid="external-harness-sync-card"]');
  const cardTitleElem = document.querySelector('[data-testid="external-harness-card-title"]');
  const hasCardTitle = Boolean(cardTitleElem) || /外部 Agent 会话召回|External Agent Recall|External Agent Transcript Recall|External Harness/i.test(currentText);
  const hasSyncNowBtn = Boolean(document.querySelector('[data-testid="external-harness-sync-now-btn"]')) || currentButtons.some(
    (btn) => /立即增量同步|立即同步|Sync Now|增量同步/i.test(btn.textContent || '')
  );
  const hasPickDirBtn = Boolean(document.querySelector('[data-testid="external-harness-pick-dir-btn"]')) || currentButtons.some(
    (btn) => /选择本地目录|Pick Directory|Pick Local Folder|选择目录/i.test(btn.textContent || '')
  );

  // If card is rendered in DOM, verify readiness
  if (cardElem || (hasCardTitle && hasSyncNowBtn)) {
    return {
      ready: true,
      hasCard: Boolean(cardElem),
      hasCardTitle,
      hasSyncNowBtn,
      hasPickDirBtn,
      bodySnippet: currentText.slice(0, 500),
    };
  }

  // Click the recall tab to activate
  const now = Date.now();
  const lastClick = Number(recallTabBtn.dataset.lastClickTime || '0');
  if (now - lastClick > 400) {
    recallTabBtn.dataset.lastClickTime = String(now);
    recallTabBtn.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
    recallTabBtn.dispatchEvent(new PointerEvent('pointerup', { bubbles: true }));
    try {
      recallTabBtn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
    } catch (_) {}
    recallTabBtn.click();
  }

  return {
    ready: false,
    hasCard: Boolean(cardElem),
    hasCardTitle,
    hasSyncNowBtn,
    hasPickDirBtn,
    bodySnippet: currentText.slice(0, 500),
  };
})()"""


@pytest.mark.chrome_e2e(
    execution_mode="SHARED",
    access_scope="NAMESPACE_WRITE",
    workload="STANDARD",
)
@pytest.mark.integration
@pytest.mark.timeout(300)
def test_memory_external_transcripts_sync_card_in_recall_tab() -> None:
    """Real Chrome MCP E2E: verify ExternalHarnessSyncCard appears and interacts in Conversation Recall tab."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)

    warm_ui_route("/settings/memory")
    ui_base = get_e2e_ui_url().rstrip("/")
    page_url = f"{ui_base}/settings/memory"

    with open_mcp_page(ui_base, timeout_ms=90_000) as (client, page):
        client.navigate(page, page_url, timeout_ms=90_000)
        dismiss_blocking_modals(client, page)
        shell = wait_for_state(client, page, SETTINGS_SHELL_READY_JS, timeout_sec=90.0)
        assert shell.get("ready") is True, shell

        memory_on = client.evaluate(page, ENABLE_MEMORY_JS, timeout_sec=15.0)
        assert isinstance(memory_on, dict) and memory_on.get("ok") is True, memory_on
        time.sleep(1.0)

        card_ready = wait_for_state(
            client,
            page,
            _NAVIGATE_RECALL_TAB_AND_VERIFY_EXTERNAL_SYNC_CARD_JS,
            timeout_sec=60.0,
        )
        assert card_ready.get("ready") is True, card_ready
