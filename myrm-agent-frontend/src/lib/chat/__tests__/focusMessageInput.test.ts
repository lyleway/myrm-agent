/**
 * The cursor lands at the end of the composer's box, and only there: the box is found by its marker, not by being the
 * first text box of the page.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { focusMessageInput } from '../focusMessageInput';

const composerBox = () => document.querySelector<HTMLTextAreaElement>('textarea[data-chat-input]');

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = '';
});

describe('focusMessageInput', () => {
  it('moves the cursor to the end of the composer box once it has rendered what was written', () => {
    document.body.innerHTML = '<textarea data-chat-input>hello</textarea>';

    focusMessageInput();
    expect(document.activeElement).toBe(document.body);

    vi.advanceTimersByTime(50);
    expect(document.activeElement).toBe(composerBox());
    expect(composerBox()?.selectionStart).toBe(5);
    expect(composerBox()?.selectionEnd).toBe(5);
  });

  it('takes the composer box even when another text box comes first on the page', () => {
    document.body.innerHTML = '<textarea id="inline-edit"></textarea><textarea data-chat-input></textarea>';

    focusMessageInput();
    vi.advanceTimersByTime(50);

    expect(document.activeElement).toBe(composerBox());
  });

  it('does nothing when the page has no composer box', () => {
    document.body.innerHTML = '<textarea id="inline-edit"></textarea>';

    focusMessageInput();
    vi.advanceTimersByTime(50);

    expect(document.activeElement).toBe(document.body);
  });
});
