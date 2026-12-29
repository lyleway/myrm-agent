/** @vitest-environment jsdom */
'use client';

import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import DesktopLiveView from '../DesktopLiveView';

const mockApiRequest = vi.fn();

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/lib/api', () => ({
  apiRequest: (...args: unknown[]) => mockApiRequest(...args),
}));

vi.mock('@/store/useChatStore', () => ({
  default: (selector?: (state: { chatId: string }) => unknown) => {
    const state = { chatId: 'chat-test' };
    return typeof selector === 'function' ? selector(state) : state;
  },
}));

vi.mock('@/store/useDesktopInspectorStore', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/store/useDesktopInspectorStore')>();
  return {
    ...actual,
    default: () => ({
      isOpen: true,
      mode: 'view',
      viewData: {
        needsPermission: true,
        screenshotBase64: '',
        mimeType: 'image/png',
        refs: {},
        appName: 'TextEdit',
        windowTitle: 'Untitled',
        scope: 'app',
        viewportWidth: 800,
        viewportHeight: 600,
        sourceChatId: 'chat-test',
        updatedAt: Date.now(),
      },
      selectedElement: null,
      instructionText: '',
      closePanel: vi.fn(),
      setMode: vi.fn(),
      selectElement: vi.fn(),
      clearSelection: vi.fn(),
      setInstructionText: vi.fn(),
      fetchSnapshot: vi.fn(),
      isSnapshotLoading: false,
    }),
  };
});

describe('DesktopLiveView PermissionBanner', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows check-failed banner when permissions API is unavailable', async () => {
    mockApiRequest.mockRejectedValueOnce(new Error('network'));

    render(<DesktopLiveView onSendInstruction={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('permissionCheckFailed')).toBeInTheDocument();
    });
    expect(screen.queryByText('permissionDenied')).not.toBeInTheDocument();
    expect(screen.getByText('permissionCheckAgain')).toBeInTheDocument();
  });

  it('shows missing-permission details when permissions API succeeds', async () => {
    mockApiRequest.mockResolvedValueOnce({
      accessibility: false,
      screen_recording: true,
      all_granted: false,
      platform: 'darwin',
      settings_deeplinks: {},
    });

    render(<DesktopLiveView onSendInstruction={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('permissionDeniedAccessibility')).toBeInTheDocument();
    });
    expect(screen.queryByText('permissionCheckFailed')).not.toBeInTheDocument();
  });
});
