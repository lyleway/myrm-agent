/** @vitest-environment jsdom */
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { MobileDrawerNav } from '../MobileDrawerNav';
import { TooltipProvider } from '@/components/primitives/tooltip';

const mocks = vi.hoisted(() => ({
  badges: { cronFailures: 2, pendingApprovals: 3, extensionConnected: false },
  remoteGateway: false,
  onNavigateCaptured: undefined as (() => void) | undefined,
}));

vi.mock('use-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'zh'));
vi.mock('@/lib/router-link', () => ({
  default: ({ children, href, onClick, ...rest }: React.ComponentProps<'a'>) => (
    <a
      href={href}
      onClick={(event) => {
        onClick?.(event);
        event.preventDefault();
      }}
      {...rest}
    >
      {children}
    </a>
  ),
}));
vi.mock('@/hooks/shell/useNavBadges', () => ({ useNavBadges: () => mocks.badges }));
vi.mock('@/lib/deploy-mode', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/deploy-mode')>()),
  isRemoteGatewayActive: () => mocks.remoteGateway,
}));
vi.mock('../NavAccountMenu', () => ({
  NavAccountMenu: ({ side, align, onNavigate }: { side?: string; align?: string; onNavigate: () => void }) => {
    mocks.onNavigateCaptured = onNavigate;
    return (
      <button type="button" data-side={side} data-align={align} onClick={onNavigate}>
        account-trigger
      </button>
    );
  },
}));
vi.mock('../NavMoreMenu', () => ({
  NavMoreMenu: ({ side, align, onNavigate }: { side?: string; align?: string; onNavigate: () => void }) => (
    <button type="button" data-side={side} data-align={align} onClick={onNavigate}>
      more-trigger
    </button>
  ),
}));
vi.mock('@/components/features/notifications/NotificationBell', () => ({
  default: ({ side, align, onNavigate }: { side?: string; align?: string; onNavigate?: () => void }) => (
    <button type="button" data-side={side} data-align={align} onClick={onNavigate}>
      bell-trigger
    </button>
  ),
}));
vi.mock('@/components/features/background-tasks/BackgroundTasksPanel', () => ({
  default: ({ trigger, side, align }: { trigger: React.ReactNode; side?: string; align?: string }) => (
    <div data-testid="tasks-wrap" data-side={side} data-align={align}>
      {trigger}
    </div>
  ),
}));
vi.mock('@/components/features/extension-slots', () => ({ ExtensionSlot: () => null }));

describe('MobileDrawerNav', () => {
  beforeAll(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
  });

  afterAll(() => {
    vi.unstubAllGlobals();
  });

  beforeEach(() => {
    mocks.badges = { cronFailures: 2, pendingApprovals: 3, extensionConnected: false };
    mocks.remoteGateway = false;
    mocks.onNavigateCaptured = undefined;
  });

  it('renders labeled mode switcher with projects badge and keeps drawer open on chat click', () => {
    const onTabChange = vi.fn();
    const onClose = vi.fn();
    render(
      <TooltipProvider>
        <MobileDrawerNav
          activeTab="work"
          onTabChange={onTabChange}
          onClose={onClose}
          isSettingsPage={false}
          lastChatUrl="/c-9"
          lastWorkUrl="/work"
          lastProjectsUrl="/projects"
          currentPathname="/work"
        />
      </TooltipProvider>,
    );

    const chatLink = screen.getByRole('link', { name: '聊天' });
    expect(chatLink).toHaveAttribute('href', '/c-9');
    expect(screen.getByRole('link', { name: /项目/ })).toHaveTextContent('5');

    fireEvent.click(chatLink);
    expect(onTabChange).toHaveBeenCalledExactlyOnceWith('chat');
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('link', { name: /项目/ }));
    expect(onTabChange).toHaveBeenLastCalledWith('projects');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('opens upward popovers and closes drawer from account, more, bell, gateway, and settings entries', () => {
    mocks.remoteGateway = true;
    const onClose = vi.fn();
    render(
      <TooltipProvider>
        <MobileDrawerNav
          activeTab="chat"
          onTabChange={vi.fn()}
          onClose={onClose}
          isSettingsPage={false}
          lastChatUrl={null}
          lastWorkUrl={null}
          lastProjectsUrl={null}
          currentPathname="/settings/models"
        />
      </TooltipProvider>,
    );

    expect(screen.getByRole('link', { name: '聊天' })).not.toHaveAttribute('aria-current');
    expect(screen.getByRole('button', { name: 'account-trigger' })).toHaveAttribute('data-side', 'top');
    expect(screen.getByRole('button', { name: 'more-trigger' })).toHaveAttribute('data-side', 'top');
    expect(screen.getByRole('button', { name: 'bell-trigger' })).toHaveAttribute('data-side', 'top');
    expect(screen.getByTestId('tasks-wrap')).toHaveAttribute('data-side', 'top');

    fireEvent.click(screen.getByRole('button', { name: 'account-trigger' }));
    fireEvent.click(screen.getByRole('button', { name: 'more-trigger' }));
    fireEvent.click(screen.getByRole('button', { name: 'bell-trigger' }));
    fireEvent.click(screen.getByRole('link', { name: '已连接远程服务器' }));
    fireEvent.click(screen.getByRole('link', { name: '设置' }));

    expect(onClose).toHaveBeenCalledTimes(5);
  });
});
