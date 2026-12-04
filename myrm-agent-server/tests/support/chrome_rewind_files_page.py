"""Page side of the live rewind flow: the scripts that open the Rewind dialog, read its file preview, confirm it and read what the rewind left.

[INPUT]
- (no project imports: the scripts are plain page code; tests.support.chrome_revert_live_page runs them)

[OUTPUT]
- open_rewind_script(): clicks the Rewind button of the nth user message and waits for the dialog
- PREVIEW_JS: the dialog's file preview as the user reads it: file rows, the scopes that are on, whether it says there is nothing to revert
- CONFIRM_JS: clicks the dialog's confirm button
- outcome_script(): waits for the dialog to close and the chat to hold the expected user messages; reports the toasts and the composer text

[POS]
Page scripts of the Rewind dialog. They open the dialog of the nth user message, read its file preview as the user reads it, press
confirm, and report the toasts and the composer text once it closes.
"""

from __future__ import annotations

_SLEEP_JS = "const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));"


def open_rewind_script(user_index: int) -> str:
    """Waits for the Rewind button of the user message at ``user_index`` to be enabled (not while a turn streams), clicks it, waits for the dialog."""
    return (
        "(async () => {"
        + _SLEEP_JS
        + r"""
  const buttons = () => document.querySelectorAll('[data-testid="rewind-message-button"]');
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    const button = buttons()[__INDEX__];
    if (button && !button.disabled) {
      button.click();
      break;
    }
    await sleep(300);
  }
  while (Date.now() < deadline) {
    if (document.querySelector('[role="dialog"]')) return { ready: true };
    await sleep(300);
  }
  return { ready: false, buttons: buttons().length };
})()"""
    ).replace("__INDEX__", str(user_index))


# Ready once the preview has settled, either on its file list or on the "nothing to revert" notice.
PREVIEW_JS = r"""(() => {
  const dialog = document.querySelector('[role="dialog"]');
  const text = dialog?.textContent || '';
  const list = dialog?.querySelector('[data-testid="rewind-files-list"]') ?? null;
  const empty = /No file snapshots are available|没有可回滚的文件快照/.test(text);
  return {
    ready: !!list || empty,
    empty,
    rows: list ? Array.from(list.children, (row) => (row.textContent || '').trim()) : [],
    scopes: Array.from(dialog?.querySelectorAll('button[aria-pressed="true"]') || [], (button) => (button.textContent || '').trim()),
    sample: text.slice(0, 400),
  };
})()"""

CONFIRM_JS = r"""(() => {
  const dialog = document.querySelector('[role="dialog"]');
  const button = Array.from(dialog?.querySelectorAll('button') || []).find((el) => /^(Rewind|回退)$/.test((el.textContent || '').trim()));
  if (!button) return { clicked: false };
  button.click();
  return { clicked: true };
})()"""


def outcome_script(user_messages: int) -> str:
    """Waits until the dialog is closed and the chat holds ``user_messages`` user messages; the toasts are collected on the way, they do not stay."""
    return (
        "(async () => {"
        + _SLEEP_JS
        + r"""
  const toasts = new Set();
  const deadline = Date.now() + 45000;
  let last = {};
  while (Date.now() < deadline) {
    document.querySelectorAll('[data-sonner-toast], [role="status"], [role="alert"]').forEach((node) => {
      const text = (node.textContent || '').trim();
      if (text) toasts.add(text);
    });
    const messages = window.__myrmChatStore?.getState?.().messages || [];
    const input = document.querySelector('[data-chat-input]');
    last = {
      dialogOpen: !!document.querySelector('[role="dialog"]'),
      userCount: messages.filter((message) => message.role === 'user').length,
      composer: input?.value || input?.textContent || '',
    };
    if (!last.dialogOpen && last.userCount === __COUNT__) return { ready: true, ...last, toasts: [...toasts] };
    await sleep(250);
  }
  return { ready: false, ...last, toasts: [...toasts] };
})()"""
    ).replace("__COUNT__", str(user_messages))
