// @vitest-environment jsdom
import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useDraftPersistence } from '@/hooks/shared/useDraftPersistence';
import {
  keptDraft,
  useWorkspaceDraftStore,
  type WorkspaceDraft,
} from '@/store/useWorkspaceDraftStore';
import type { WorkspaceTextSnapshot } from '@/services/workspaceText';

let mockWindowLabel = 'main';
type Listener = () => void;
const listeners = new Map<string, Listener>();
const mockUnlisten = vi.fn();
const mockInvoke = vi.fn<(...args: unknown[]) => Promise<unknown>>(async () => true);

vi.mock('@/lib/deploy-mode', () => ({ isTauriRuntime: () => true }));
vi.mock('@tauri-apps/api/window', () => ({
  getCurrentWindow: () => ({ label: mockWindowLabel }),
}));
vi.mock('@tauri-apps/api/event', () => ({
  listen: vi.fn(async (name: string, callback: Listener) => {
    listeners.set(name, callback);
    return mockUnlisten;
  }),
}));
vi.mock('@tauri-apps/api/core', () => ({
  invoke: (...args: unknown[]) => mockInvoke(...args),
}));

import { useDesktopWindowRelease } from '../useDesktopWindowRelease';

const WORKSPACE_DRAFT_KEY = 'myrm_workspace_drafts_release_v1';

function snapshot(): WorkspaceTextSnapshot {
  return {
    path: '/ws/a.txt',
    name: 'a.txt',
    content: 'original',
    version: 'v1',
    size: 8,
    editable: true,
    readonlyReason: null,
    truncated: false,
  };
}

beforeEach(() => {
  listeners.clear();
  mockWindowLabel = 'main';
  window.localStorage.clear();
  useWorkspaceDraftStore.setState({ drafts: {} });
  vi.clearAllMocks();
});

describe('useDesktopWindowRelease', () => {
  it('registers the release listener only on the main window', async () => {
    mockWindowLabel = 'session-1';
    renderHook(() => useDesktopWindowRelease());
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(listeners.has('app:save-drafts-and-release')).toBe(false);
  });

  it('flushes composer and workspace drafts, then acknowledges the release', async () => {
    renderHook(() => {
      useDesktopWindowRelease();
      useDraftPersistence('chat-9', 'last words', 5000);
    });
    await waitFor(() => expect(listeners.has('app:save-drafts-and-release')).toBe(true));
    useWorkspaceDraftStore.getState().keep('/ws', '/ws/a.txt', snapshot(), 'edited');

    listeners.get('app:save-drafts-and-release')?.();

    await waitFor(() => expect(mockInvoke).toHaveBeenCalledWith('acknowledge_window_release', { draftsSaved: true }));
    const composer = JSON.parse(window.localStorage.getItem('myrm_draft_chat-9') ?? '{}') as {
      content?: string;
    };
    expect(composer.content).toBe('last words');
    const drafts = JSON.parse(window.localStorage.getItem(WORKSPACE_DRAFT_KEY) ?? '[]') as WorkspaceDraft[];
    expect(drafts).toHaveLength(1);
    expect(drafts[0].text).toBe('edited');
  });

  it('reports draftsSaved=false when localStorage rejects saving workspace drafts', async () => {
    renderHook(() => useDesktopWindowRelease());
    await waitFor(() => expect(listeners.has('app:save-drafts-and-release')).toBe(true));
    useWorkspaceDraftStore.getState().keep('/ws', '/ws/a.txt', snapshot(), 'must keep');

    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Quota exceeded', 'QuotaExceededError');
    });
    try {
      listeners.get('app:save-drafts-and-release')?.();
      await waitFor(() =>
        expect(mockInvoke).toHaveBeenCalledWith('acknowledge_window_release', { draftsSaved: false }),
      );
    } finally {
      setItem.mockRestore();
    }
  });

  it('reports draftsSaved=false when localStorage rejects flushing composer drafts', async () => {
    renderHook(() => {
      useDesktopWindowRelease();
      useDraftPersistence('chat-fail', 'unsent prompt', 5000);
    });
    await waitFor(() => expect(listeners.has('app:save-drafts-and-release')).toBe(true));

    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Quota exceeded', 'QuotaExceededError');
    });
    try {
      listeners.get('app:save-drafts-and-release')?.();
      await waitFor(() =>
        expect(mockInvoke).toHaveBeenCalledWith('acknowledge_window_release', { draftsSaved: false }),
      );
    } finally {
      setItem.mockRestore();
    }
  });

  it('restores workspace drafts saved by the previous released window', async () => {
    const saved: WorkspaceDraft = {
      workspace: '/ws',
      path: '/ws/a.txt',
      base: snapshot(),
      text: 'restored text',
      editedAt: 123,
    };
    window.localStorage.setItem(WORKSPACE_DRAFT_KEY, JSON.stringify([saved]));

    renderHook(() => useDesktopWindowRelease());

    await waitFor(() => expect(keptDraft('/ws', '/ws/a.txt')?.text).toBe('restored text'));
    expect(window.localStorage.getItem(WORKSPACE_DRAFT_KEY)).toBeNull();
  });
});
