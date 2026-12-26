/** @vitest-environment jsdom */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { OPEN_VISUAL_DESKTOP_EVENT } from '@/lib/visualDesktopEvents';
import useChatStore from '@/store/useChatStore';
import useDesktopInspectorStore from '@/store/useDesktopInspectorStore';
import { useUserQuestionNavStore } from '../question-nav/useUserQuestionNavStore';

const mocks = vi.hoisted(() => ({
  sandbox: false,
  canUseVnc: true,
}));

const stableT = (key: string) => key;
vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));
vi.mock('@/lib/deploy-mode', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/deploy-mode')>()),
  isSandbox: () => mocks.sandbox,
}));
vi.mock('@/hooks/billing/useFeatureEntitlements', () => ({
  useFeatureEntitlements: () => ({ canUseVnc: mocks.canUseVnc }),
}));
vi.mock('../SessionExportModal', () => ({
  SessionExportModal: ({ open, initialFormat }: { open: boolean; initialFormat?: string }) => (
    <div data-testid="export-modal" data-open={String(open)} data-format={initialFormat ?? ''} />
  ),
}));
vi.mock('@/components/primitives/dropdown-menu', () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuItem: ({ children, onClick }: { children: React.ReactNode; onClick?: () => void }) => (
    <button type="button" onClick={onClick}>
      {children}
    </button>
  ),
}));

import { SessionActionsMenu } from '../SessionActionsMenu';

describe('SessionActionsMenu', () => {
  beforeEach(() => {
    mocks.sandbox = false;
    mocks.canUseVnc = true;
    useChatStore.setState({ chatHistoryItems: [], currentBuiltinTools: [] });
    useDesktopInspectorStore.setState({ isOpen: false });
    useUserQuestionNavStore.getState().reset();
  });

  it('opens the export modal from the menu and listens for Slash export events', () => {
    render(<SessionActionsMenu chatId="chat-1" />);
    expect(screen.getByTestId('export-modal')).toHaveAttribute('data-open', 'false');

    fireEvent.click(screen.getByText('exportChat.action'));
    expect(screen.getByTestId('export-modal')).toHaveAttribute('data-open', 'true');

    act(() => {
      window.dispatchEvent(
        new CustomEvent('myrm:open-session-export', { detail: { chatId: 'chat-1', format: 'md' } }),
      );
    });
    expect(screen.getByTestId('export-modal')).toHaveAttribute('data-format', 'markdown');
  });

  it('dispatches the live desktop event and toggles desktop inspector only when computer_use is enabled', () => {
    const listener = vi.fn();
    window.addEventListener(OPEN_VISUAL_DESKTOP_EVENT, listener);
    const { rerender } = render(<SessionActionsMenu chatId="chat-1" />);

    expect(screen.queryByText('sessionActions.openDesktopInspector')).toBeNull();
    fireEvent.click(screen.getByText('sessionActions.openDesktop'));
    expect(listener).toHaveBeenCalledOnce();

    act(() => {
      useChatStore.setState({ currentBuiltinTools: ['computer_use'] });
    });
    rerender(<SessionActionsMenu chatId="chat-1" />);
    fireEvent.click(screen.getByText('sessionActions.openDesktopInspector'));
    expect(useDesktopInspectorStore.getState().isOpen).toBe(true);
    window.removeEventListener(OPEN_VISUAL_DESKTOP_EVENT, listener);
  });

  it('shows the prompt outline entry only when there are at least two user questions and opens the drawer', () => {
    const { rerender } = render(<SessionActionsMenu chatId="chat-1" />);
    expect(screen.queryByText('outlineDrawerTitle')).toBeNull();

    act(() => {
      useUserQuestionNavStore.getState().syncMessages([
        { messageId: 'm1', role: 'user', content: 'Q1' },
        { messageId: 'm2', role: 'assistant', content: 'A1' },
        { messageId: 'm3', role: 'user', content: 'Q2' },
      ]);
    });
    rerender(<SessionActionsMenu chatId="chat-1" />);
    fireEvent.click(screen.getByText('outlineDrawerTitle'));
    expect(useUserQuestionNavStore.getState().isOutlineOpen).toBe(true);
  });
});
