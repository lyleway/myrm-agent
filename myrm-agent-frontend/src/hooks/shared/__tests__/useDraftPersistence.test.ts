// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPendingDraftPersistence, useDraftPersistence } from '../useDraftPersistence';

beforeEach(() => {
  window.localStorage.clear();
  vi.useFakeTimers();
});

afterEach(() => {
  flushPendingDraftPersistence();
  vi.useRealTimers();
});

describe('useDraftPersistence window-release flush', () => {
  it('writes the latest composer text immediately before the debounce fires', () => {
    const { result, unmount } = renderHook(() => useDraftPersistence('chat-1', 'draft in progress', 5000));
    expect(result.current.initialDraft).toBeNull();
    expect(window.localStorage.getItem('myrm_draft_chat-1')).toBeNull();

    flushPendingDraftPersistence();

    const saved = JSON.parse(window.localStorage.getItem('myrm_draft_chat-1') ?? '{}') as {
      content?: string;
    };
    expect(saved.content).toBe('draft in progress');
    unmount();
  });

  it('cancels a pending timer so a stale value cannot overwrite after unmount', () => {
    const { unmount } = renderHook(() => useDraftPersistence('chat-2', 'first', 5000));
    unmount();
    flushPendingDraftPersistence();
    vi.advanceTimersByTime(6000);
    expect(window.localStorage.getItem('myrm_draft_chat-2')).toBeNull();
  });

  it('clears storage when the flushed draft is empty', () => {
    window.localStorage.setItem(
      'myrm_draft_chat-3',
      JSON.stringify({ content: 'old', timestamp: 1 }),
    );
    renderHook(() => useDraftPersistence('chat-3', '   ', 5000));

    flushPendingDraftPersistence();

    expect(window.localStorage.getItem('myrm_draft_chat-3')).toBeNull();
  });
});
