"""Page side of the trace-lineage flow: the scripts that read the trace dialog and drive the replay player of a finished turn.

[INPUT]
- (none: the scripts run in the chat page; the test that polls them owns the browser session)

[OUTPUT]
- OPEN_DIAGNOSTICS_JS: opens the performance-diagnostics or trace view of the finished turn, dismissing blocking modals first
- trace_dialog_probe_js(): reads the trace view and the tool-call cards named by the tool names it is given
- ENTER_REPLAY_JS: presses "Enter Replay" in the trace view and reports the button it pressed
- REPLAY_END_STATE_JS: scrubs the replay player to its end and reports the tool chips, the inspector and the length of the replay it shows

[POS]
Page scripts of the trace-lineage Chrome E2E. Each returns a dict whose ``ready`` flag the caller polls; every label they match
accepts both shipped locales (zh and en).
"""

from __future__ import annotations

import json

# Clicks the assistant message "performance diagnostics" button (any locale).
# On failure dumps the page URL, message-region state and full aria-label list so
# a not-yet-hydrated message list is distinguishable from a genuinely missing button.
OPEN_DIAGNOSTICS_JS = """(() => {
  // First, dismiss any blocking onboarding/migration modals if present
  try {
    localStorage.setItem('myrm.proactive.dismissed.migration-discovery', 'forever');
    localStorage.setItem('myrm_onboarding_complete', 'true');
    localStorage.setItem('myrm_boot_shown', '1');
  } catch (e) {}

  const isTraceOrAnalyticsDialog = (d) =>
    /执行回放|Execution Trace|Execution Replay|执行轨迹|耗时|性能诊断|Session Analytics|Performance|运行分析|运行诊断/.test(d.innerText || '');

  const dialogs = Array.from(document.querySelectorAll('.fixed.inset-0'));
  const activeAnalytics = dialogs.find(isTraceOrAnalyticsDialog);
  if (activeAnalytics) {
    return { ready: true, dialogCount: dialogs.length };
  }

  // Dismiss non-analytics modals (e.g. competitor data migration / onboarding)
  dialogs.forEach((d) => {
    if (!isTraceOrAnalyticsDialog(d)) {
      Array.from(d.querySelectorAll('button')).forEach((b) => {
        const text = (b.textContent || '').trim();
        if (/稍后再说|Later|Skip for now|关闭|Dismiss|Not now|跳过|Skip/i.test(text)) {
          b.click();
        }
      });
    }
  });

  const allButtons = Array.from(document.querySelectorAll('button'));
  let btn = allButtons.find((b) =>
    /性能诊断|耗时与性能诊断|Performance Diagnostics|Diagnostics/i.test(
      (b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') + ' ' + (b.innerText || ''),
    ),
  );
  if (!btn) {
    // Also check dual-tab trace button in ChatWindow header
    btn = allButtons.find((b) =>
      /执行轨迹|Execution Trace|Trace/i.test(
        (b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') + ' ' + (b.innerText || ''),
      ),
    );
  }
  if (!btn) {
    // If not found in DOM by text, try triggering setActiveSessionAnalyticsId directly via bridge/store
    const bridge = window.__MYRM_E2E_CHAT__;
    const store = window.__myrmChatStore?.getState?.();
    const snap = bridge?.turnSnapshot?.() ?? {};
    const msgs = Array.isArray(store?.messages) ? store.messages : [];
    const lastAssistant = msgs.slice().reverse().find((m) => m?.role === 'assistant');
    const chatId = snap.chatId || store?.chatId;
    if (chatId && store?.setActiveSessionAnalyticsId) {
      if (lastAssistant?.messageId && store?.setActiveSessionAnalyticsMessageId) {
        store.setActiveSessionAnalyticsMessageId(lastAssistant.messageId);
      }
      store.setActiveSessionAnalyticsId(chatId);
    }
  } else {
    btn.click();
    btn.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
  }

  const afterAnalytics = Array.from(document.querySelectorAll('.fixed.inset-0')).find(isTraceOrAnalyticsDialog);
  if (afterAnalytics) {
    return { ready: true };
  }
  // Check if dual-tab trace container is already mounted
  const inlineTimeline = document.querySelector('[data-testid="execution-trace-timeline"]') ||
    Array.from(document.querySelectorAll('div')).find((d) => /执行轨迹|Execution Trace/.test(d.innerText || '') && /工具调用|Tool Calls|LLM/i.test(d.innerText || ''));
  if (inlineTimeline) {
    return { ready: true, inline: true };
  }
  if (!btn) {
    const bodyText = document.body?.innerText || '';
    const hasMsgRegion = /搜索对话|新对话|发送|Send/.test(bodyText);
    const hasAssistantBlock = /助手|assistant|Assistant/.test(bodyText);
    const store = window.__myrmChatStore?.getState?.();
    return {
      ready: false,
      reason: 'no-diagnostics-button',
      path: location.pathname,
      hasMsgRegion,
      hasAssistantBlock,
      hasLoading: /加载中|Loading|加载/.test(bodyText),
      bodySnip: bodyText.slice(0, 150),
      ariaLabels: allButtons.slice(0, 40).map((b) => b.getAttribute('aria-label') || b.getAttribute('title') || ''),
      storeChatId: store?.chatId,
      storeMsgCount: store?.messages?.length,
      storeLoading: store?.loading,
    };
  }
  return { ready: false, reason: 'clicked-waiting-dialog' };
})()"""


# Reports the execution trace view (either in a dialog or in the dual-tab trace container),
# and reports the shell tool-call card (matched by the injected tool name).
def trace_dialog_probe_js(tool_names: list[str]) -> str:
    names_js = json.dumps(tool_names)
    return f"""(() => {{
      const dialogs = Array.from(document.querySelectorAll('.fixed.inset-0'));
      let container = dialogs.find((d) =>
        /执行回放|Execution Trace|Execution Replay|执行轨迹|性能表现|Token|耗时|用量|Session Analytics|运行时长/.test(d.innerText || ''),
      );
      if (!container) {{
        // Check inline trace timeline view if dual-tab was switched
        const inlineTimeline = document.querySelector('[data-testid="execution-trace-timeline"]') ||
          Array.from(document.querySelectorAll('div')).find((d) => /执行轨迹|Execution Trace/.test(d.innerText || '') && /工具调用|Tool Calls|LLM/i.test(d.innerText || ''));
        if (inlineTimeline) {{
          container = inlineTimeline;
        }}
      }}
      if (!container) {{
        return {{
          ready: false,
          reason: 'no-trace-dialog',
          dialogCount: dialogs.length,
          firstDialogText: (dialogs[0]?.innerText || '').slice(0, 300),
        }};
      }}
      const text = container.innerText || '';
      const names = {names_js};
      const visible = names.filter((n) => n && text.includes(n));
      const toolRows = Array.from(container.querySelectorAll('button')).filter((b) =>
        names.some((n) => n && (b.textContent || '').includes(n)),
      );
      return {{
        ready: visible.length > 0 || /bash|terminal|exec|shell/i.test(text),
        visible,
        toolRows: toolRows.length,
        hasEnterReplay: /播放录像|Enter Replay|进入回放/.test(text),
        textSnippet: text.slice(0, 300),
      }};
    }})()"""


# Clicks the "Enter Replay" button inside the trace dialog (any locale).
# Reports the exact button text that was clicked so a wrong-target click is visible.
# On failure it dumps the dialog inventory + button list + page error state so a
# disappearing Enter-Replay button (dialog closed / page crashed / trace loading)
# is diagnosable instead of an opaque timeout.
ENTER_REPLAY_JS = """(() => {
  const dialogs = Array.from(document.querySelectorAll('.fixed.inset-0'));
  const dialog = dialogs.find((d) =>
    /执行回放|Execution Trace|Execution Replay|执行轨迹|性能表现|Session Analytics/.test(d.innerText || ''),
  );
  const scope = dialog || document.body;
  const btn = Array.from(scope.querySelectorAll('button')).find((b) =>
    /播放录像|Enter Replay|进入回放/.test((b.textContent || '').trim()),
  );
  if (!btn) {
    const bodyText = document.body?.innerText || '';
    return {
      ready: false,
      reason: 'no-replay-button',
      hasDialog: Boolean(dialog),
      dialogCount: dialogs.length,
      dialogText: dialogs
        .map((d) => (d.innerText || '').slice(0, 150))
        .slice(0, 3),
      buttons: Array.from(scope.querySelectorAll('button'))
        .map((b) => (b.textContent || '').trim().slice(0, 40))
        .slice(0, 25),
      hasLoadingText: /加载中|Loading|加载/.test(bodyText),
      bodyErr: /应用出错了/.test(bodyText),
      bodyText: bodyText.slice(0, 200),
    };
  }
  btn.click();
  return {
    ready: true,
    clickedText: (btn.textContent || '').trim().slice(0, 60),
    inDialog: Boolean(dialog),
  };
})()"""

# Probes the replay player: drags the scrubber to the end, then reports the tool
# chips visible in the "mind view" column, whether the inspector painted and the
# "played / total" seconds of the controls (the total is the span of the replay's
# events, so a time read in the wrong zone shows up as hours).
# Mind/chat/inspector labels differ per locale ("Mind Window" / "UI State" in en,
# "脑电波" / "界面" in zh), so the regexes accept every shipped translation.
REPLAY_END_STATE_JS = """(() => {
  const root = document.querySelector('[role="application"]');
  if (!root) {
    const dialogs = Array.from(document.querySelectorAll('.fixed.inset-0'));
    const bodyText = document.body?.innerText || '';
    // Track whether the E2E fetch router's readiness promise is settled. If the
    // private backend half-dies (accepts TCP but never answers), the proxy keeps
    // every /api/v1 fetch pending forever and the replay player's message load
    // never settles -> no [role="application"]. Sampling the marker across the
    // probe loop tells "pending" (half-dead backend) from "rejected" (backend
    // down) from "resolved" (backend fine, so the issue is elsewhere).
    const rp = window.__MYRM_E2E_RUNTIME_READY__;
    if (rp && !window.__E2E_RP_MARK__) {
      window.__E2E_RP_MARK__ = 'pending';
      rp.then(
        () => { window.__E2E_RP_MARK__ = 'resolved'; },
        () => { window.__E2E_RP_MARK__ = 'rejected'; },
      );
    }
    // Decide whether the trace dialog actually switched into replay mode: if it
    // still shows the Enter Replay button and no Session Replay title, the click
    // never flipped replayMode (wrong button target / state not committed).
    const traceDialog = dialogs.find((d) =>
      /Execution Replay|执行回放|Execution Trace|执行轨迹|性能表现|Session Analytics/.test(d.innerText || ''),
    );
    const traceText = traceDialog ? traceDialog.innerText : '';
    return {
      ready: false,
      reason: 'no-replay-root',
      dialogCount: dialogs.length,
      dialogText: dialogs
        .map((d) => (d.innerText || '').slice(0, 120))
        .slice(0, 3),
      traceDialogFound: Boolean(traceDialog),
      traceDialogStillHasEnterReplay: /Enter Replay|播放录像|进入回放/.test(traceText),
      traceDialogHasReplayTitle: /Session Replay|录像回放/.test(traceText),
      traceDialogText: traceText.slice(0, 600),
      hasLoadingText: /加载中|Loading|加载/.test(bodyText),
      bodyErr: /应用出错了|Application error|page error/i.test(bodyText),
      runtimeReady: window.__E2E_RP_MARK__ || (rp ? 'probing' : 'absent'),
      apiBase: String(window.__MYRM_E2E_API_BASE__ || ''),
      readyState: document.readyState,
      bodyText: bodyText.slice(0, 250),
    };
  }
  const text = root.innerText || '';
  if (!/录像回放|Session Replay|Replay|回放/.test(text)) {
    return { ready: false, reason: 'no-replay-title', text: text.slice(0, 200) };
  }
  // BRIDGE_POLL evaluates synchronously (no awaitPromise), so this probe must
  // never return a Promise. Scrub once on the first poll, then let _wait_ui_state
  // re-poll after React has flushed the scrubbed frame.
  const range = root.querySelector('input[type="range"]');
  if (range && !window.__MYRM_SCRUBBED__) {
    window.__MYRM_SCRUBBED__ = true;
    const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(range), 'value');
    setter.set.call(range, String(range.max));
    range.dispatchEvent(new Event('input', { bubbles: true }));
    range.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    return { ready: false, reason: 'scrubbing' };
  }
  const text2 = root.innerText || '';
  const hasMindView = /脑电波|Mind View|Mind Window|Brain/.test(text2);
  const hasChatView = /界面|Chat View|UI State|Chat/.test(text2);
  const hasInspector = /原始参数|Inspector/.test(text2);
  const chips = Array.from(root.querySelectorAll('.rounded-full')).filter((el) =>
    /bash|terminal|shell|exec|command/i.test((el.textContent || '').trim()),
  );
  const length = /(\\d+(?:\\.\\d+)?)s\\s*\\/\\s*(\\d+(?:\\.\\d+)?)s/.exec(text2);
  return {
    ready: hasMindView && hasChatView && hasInspector && length !== null,
    hasMindView,
    hasChatView,
    hasInspector,
    toolChips: chips.length,
    playedSeconds: length ? Number(length[1]) : null,
    totalSeconds: length ? Number(length[2]) : null,
    text: text2.slice(0, 500),
  };
})()"""
