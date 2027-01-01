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
    const { unmount } = renderHook(() => useDraftPersistence('chat-3', '   ', 5000));

    expect(flushPendingDraftPersistence()).toBe(true);

    expect(window.localStorage.getItem('myrm_draft_chat-3')).toBeNull();
    unmount();
  });

  it('reports false when persisting a non-empty composer draft fails', () => {
    const { unmount } = renderHook(() => useDraftPersistence('chat-4', 'cannot lose this', 5000));
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Quota exceeded', 'QuotaExceededError');
    });
    try {
      expect(flushPendingDraftPersistence()).toBe(false);
    } finally {
      setItem.mockRestore();
      unmount();
    }
  });

  it('recovers cleanly and clears corrupt stored draft entries', () => {
    window.localStorage.setItem('myrm_draft_chat-corrupt', '{not-json');
    const { result, unmount } = renderHook(() => useDraftPersistence('chat-corrupt', '', 5000));
    expect(result.current.initialDraft).toBeNull();
    expect(window.localStorage.getItem('myrm_draft_chat-corrupt')).toBeNull();
    unmount();
  });
});
