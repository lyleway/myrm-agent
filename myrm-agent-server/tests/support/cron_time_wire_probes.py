"""The page-side scripts of the cron time-wire Chrome E2E: read a job's card and the heartbeat panel, open a job's panel, set
the expiry and save.

[INPUT]
- tests.support.cron_delivery_health_probes::HOST_PRELUDE, probe (POS: the page binding and the placeholder filler that the
  probes of the cron pages share)

[OUTPUT]
- CARD: one poll step that reports the lines of the job's card in the list, and the zone and language the page runs in
- OPEN_PANEL: one poll step that opens the job from its card and reports, side by side, what the panel's expiry input holds
  and what the same instant reads on the page's own clock, and whether the panel shows the start of the job's run the way
  the page formats a time
- SET_EXPIRY_AND_SAVE: type a time into the expiry input (the one the spec's ``text`` names, none when it is ``null``, or the
  time ``daysAgo`` days back when the spec has no ``text``) and press Save the way a user does, then report whether the
  message the test waits for was on the page
- HEARTBEAT: one poll step that reports the heartbeat panel's last-check and next-check lines next to what the same instants
  read on the page's own clock, and what the next check would read if its server text were taken for local time

[POS]
Used by tests/e2e/test_cron_time_wire_chrome_e2e.py; split out so that file stays the scenario.
"""

from __future__ import annotations

from tests.support.cron_delivery_health_probes import HOST_PRELUDE, probe

__all__ = ["CARD", "HEARTBEAT", "HOST_PRELUDE", "OPEN_PANEL", "SET_EXPIRY_AND_SAVE", "probe"]

# What every poll step reports besides its own fields: the page's language and zone, which the test checks against the
# zone it pinned, and the facts `wait_for_state` reads to tell a blank or errored page, which it reloads, from one that is
# still loading. A document that is still loading has no body, so the page text is read with `?.`.
_PAGE_FACTS = """
  const bodyText = doc.body?.innerText || '';
  const page = {
    lang: doc.documentElement?.lang,
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    tail: bodyText.slice(-300),
    bodyLength: bodyText.length,
    errorOverlay: !!doc.querySelector('nextjs-portal')?.shadowRoot?.querySelector('[data-nextjs-dialog]'),
  };
"""

_FIND_CARD = """
  const cardOf = () => Array.from(doc.querySelectorAll('[role="button"]')).find((el) => (el.textContent || '').includes(__NAME__));
"""

# The card's badges are lines of its text. The test looks for a whole line, because the schedule label ("every 180 minutes")
# sits in the same card and a substring of the card's text could not tell the next run from it.
CARD = (
    _PAGE_FACTS
    + _FIND_CARD
    + """
  const card = cardOf();
  return {
    ...page,
    ready: Boolean(card),
    lines: card ? card.innerText.split('\\n').map((line) => line.trim()).filter(Boolean) : [],
  };
"""
)

# The user opens the job from its card in the list. Once the job is open the card is gone, so this clicks at most once per
# list; a reload lands on the list again and is followed by the same click. The expected value is written the way the
# input holds a time (`YYYY-MM-DDTHH:mm`), from the instant's own parts on the page's clock, so it does not go through the
# code under test.
OPEN_PANEL = (
    _PAGE_FACTS
    + _FIND_CARD
    + """
  const spec = __SPEC__;
  const input = doc.querySelector('input[type="datetime-local"]');
  const card = input ? null : cardOf();
  if (card && Date.now() - Number(card.dataset.e2eOpenedAt || 0) > 15000) {
    card.dataset.e2eOpenedAt = String(Date.now());
    card.click();
  }
  const pad = (n) => String(n).padStart(2, '0');
  const at = new Date(spec.expiresMs);
  const expected = `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:${pad(at.getMinutes())}`;
  const started = new Intl.DateTimeFormat(page.lang, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(spec.startedMs));
  const startShown = bodyText.includes(started);
  return {
    ...page,
    // The run list loads after the panel opens, so its time is only waited for when the test asks for it.
    ready: input !== null && bodyText.includes(spec.expiresLabel) && (!spec.requireStart || startShown),
    value: input ? input.value : null,
    expected,
    started,
    startShown,
  };
"""
)

# A controlled input only takes a value its own setter writes, and it commits it on the next `input` event, so the typing
# and the press are separate steps: the press must not outrun the commit. A toast lives a few seconds and a poll comes
# every quarter of a second, so from the press on the page keeps its own watch and leaves a mark that outlives the toast.
SET_EXPIRY_AND_SAVE = (
    _PAGE_FACTS
    + """
  const spec = __SPEC__;
  if (doc.body?.dataset.e2eToastSeen === '1') {
    return { ...page, ready: true, stage: 'seen' };
  }
  const input = doc.querySelector('input[type="datetime-local"]');
  const editor = input ? input.closest('.space-y-2') : null;
  const save = editor
    ? Array.from(editor.querySelectorAll('button')).find((button) => (button.textContent || '').trim() === spec.saveLabel)
    : null;
  if (!input || !save) {
    return { ...page, ready: false, stage: 'no-editor' };
  }
  if (!input.dataset.e2eTyped) {
    const pad = (n) => String(n).padStart(2, '0');
    const written = (at) => `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:${pad(at.getMinutes())}`;
    const text = 'text' in spec ? spec.text : written(new Date(Date.now() - spec.daysAgo * 86400000));
    if (text !== null) {
      const setter = Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype, 'value').set;
      setter.call(input, text);
      input.dispatchEvent(new win.Event('input', { bubbles: true }));
    }
    input.dataset.e2eTyped = '1';
    return { ...page, ready: false, stage: 'typed', typed: text };
  }
  if (!save.dataset.e2ePressed) {
    save.dataset.e2ePressed = '1';
    const watch = win.setInterval(() => {
      if ((doc.body?.innerText || '').includes(spec.message)) {
        doc.body.dataset.e2eToastSeen = '1';
        win.clearInterval(watch);
      }
    }, 50);
    win.setTimeout(() => win.clearInterval(watch), 20000);
    save.click();
    return { ...page, ready: false, stage: 'pressed' };
  }
  return { ...page, ready: false, stage: 'waiting', value: input.value };
"""
)

# The heartbeat panel prints its checks as lines of the settings page, "<label>: <date and time>", the last one followed by the
# result of the run. The labels are the page language's, which only the page knows. The expected lines are written from the
# instants the test computed, by the same `toLocaleString` the panel uses, so they differ from the lines of a panel that took a
# server time for local time by the page zone's offset, which `misreadNext` shows.
HEARTBEAT = (
    _PAGE_FACTS
    + """
  const spec = __SPEC__;
  const labels = spec.labels[page.lang];
  const lines = bodyText.split('\\n').map((line) => line.trim());
  const lineOf = (label) => (label ? lines.find((line) => line.startsWith(`${label}: `)) ?? null : null);
  const last = lineOf(labels?.last);
  const next = lineOf(labels?.next);
  const shown = (ms) => new Date(ms).toLocaleString();
  // The text's wall-clock digits taken for the page's local time: what a page that dropped the text's offset would show.
  const [year, month, day, hour, minute, second] = spec.nextText.match(/\\d+/g).slice(0, 6).map(Number);
  const misreadMs = new Date(year, month - 1, day, hour, minute, second).getTime();
  return {
    ...page,
    ready: last !== null && next !== null,
    last,
    next,
    expectedLast: labels ? `${labels.last}: ${shown(spec.lastMs)}` : null,
    expectedNext: labels ? `${labels.next}: ${shown(spec.nextMs)}` : null,
    misreadNext: labels ? `${labels.next}: ${shown(misreadMs)}` : null,
  };
"""
)
