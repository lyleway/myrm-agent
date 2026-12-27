import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ChatSessionHeader, { type ChatWindowTab } from '../ChatSessionHeader';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('../AgentIdentityChip', () => ({
  AgentIdentityChip: ({ variant }: { variant?: string }) => (
    <div data-testid="agent-identity-chip" data-variant={variant} />
  ),
}));
vi.mock('../ParentChatLink', () => ({
  ParentChatLink: ({ chatId }: { chatId: string }) => <div data-testid="parent-link">{chatId}</div>,
}));
vi.mock('../ChatCronLink', () => ({
  ChatCronLink: ({ chatId }: { chatId: string }) => <div data-testid="cron-link">{chatId}</div>,
}));
vi.mock('../DashboardWorkspaceLink', () => ({
  DashboardWorkspaceLink: () => <div data-testid="workspace-link" />,
}));
vi.mock('../SessionLiveRail', () => ({
  SessionLiveRail: ({ chatId, onPendingMemoryClick }: { chatId: string; onPendingMemoryClick: () => void }) => (
    <button type="button" data-testid="session-live-rail" data-chat={chatId} onClick={onPendingMemoryClick}>
      live-rail
    </button>
  ),
}));
vi.mock('../SessionActionsMenu', () => ({
  SessionActionsMenu: ({ chatId }: { chatId: string }) => <div data-testid="session-actions-menu">{chatId}</div>,
}));
vi.mock('@/components/features/message-actions/SessionRevertButton', () => ({
  default: ({ sessionId }: { sessionId: string }) => <div data-testid="revert-button">{sessionId}</div>,
}));

function header(
  chatId: string,
  activeTab: ChatWindowTab = 'chat',
  onTabChange: (tab: ChatWindowTab) => void = vi.fn(),
  onPendingMemoryClick: () => void = vi.fn(),
) {
  return (
    <ChatSessionHeader
      chatId={chatId}
      activeTab={activeTab}
      onTabChange={onTabChange}
      onPendingMemoryClick={onPendingMemoryClick}
    />
  );
}

const chatTab = () => screen.getByRole('button', { name: 'Chat' });
const traceTab = () => screen.getByRole('button', { name: 'Trace' });

beforeEach(() => {
  vi.resetAllMocks();
});

describe('ChatSessionHeader', () => {
  it('mounts the identity chip, session links, live rail, revert button, tabs, and actions menu', () => {
    const onPendingMemoryClick = vi.fn();
    render(header('chat-a', 'chat', vi.fn(), onPendingMemoryClick));

    expect(screen.getByTestId('agent-identity-chip')).toHaveAttribute('data-variant', 'header');
    expect(screen.getByTestId('parent-link')).toHaveTextContent('chat-a');
    expect(screen.getByTestId('cron-link')).toHaveTextContent('chat-a');
    expect(screen.getByTestId('workspace-link')).toBeInTheDocument();
    expect(screen.getByTestId('session-live-rail')).toHaveAttribute('data-chat', 'chat-a');
    expect(screen.getByTestId('revert-button')).toHaveTextContent('chat-a');
    expect(screen.getByTestId('session-actions-menu')).toHaveTextContent('chat-a');

    fireEvent.click(screen.getByTestId('session-live-rail'));
    expect(onPendingMemoryClick).toHaveBeenCalledOnce();
  });

  it.each([
    ['chat', true, false],
    ['trace', false, true],
  ] as const)('marks only the %s tab as pressed while it is active', (activeTab, chatPressed, tracePressed) => {
    render(header('chat-a', activeTab));

    expect(chatTab()).toHaveAttribute('aria-pressed', String(chatPressed));
    expect(traceTab()).toHaveAttribute('aria-pressed', String(tracePressed));
  });

  it('reports the tab the user picks, the active one included', () => {
    const onTabChange = vi.fn();
    render(header('chat-a', 'chat', onTabChange));

    fireEvent.click(traceTab());
    fireEvent.click(chatTab());

    expect(onTabChange.mock.calls).toEqual([['trace'], ['chat']]);
  });

  it('updates every session-bound entry when switching chats', () => {
    const { rerender } = render(header('chat-a'));
    rerender(header('chat-b'));

    expect(screen.getByTestId('parent-link')).toHaveTextContent('chat-b');
    expect(screen.getByTestId('cron-link')).toHaveTextContent('chat-b');
    expect(screen.getByTestId('revert-button')).toHaveTextContent('chat-b');
    expect(screen.getByTestId('session-actions-menu')).toHaveTextContent('chat-b');
  });
});
