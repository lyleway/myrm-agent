/** @vitest-environment jsdom */
import { render, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApprovalPayload } from '@/store/useApprovalStore';

interface RouteMatchLike {
  handle?: unknown;
  params?: Record<string, string | undefined>;
}

const mocks = vi.hoisted(() => ({
  pathname: '/projects',
  searchParams: new URLSearchParams({ approval: 'task-ap-1', tab: 'tasks' }),
  matches: [] as RouteMatchLike[],
  replace: vi.fn(),
  push: vi.fn(),
  openApproval: vi.fn(),
  fetchPendingApprovals: vi.fn<() => Promise<ApprovalPayload[]>>(),
}));

vi.mock('@/lib/router', () => ({
  usePathname: () => mocks.pathname,
  useSearchParams: () => mocks.searchParams,
  useMatches: () => mocks.matches,
  useRouter: () => ({ replace: mocks.replace, push: mocks.push, prefetch: vi.fn() }),
}));

vi.mock('@/hooks/approval/usePendingApprovalsRecovery', () => ({
  fetchPendingApprovals: mocks.fetchPendingApprovals,
}));

vi.mock('@/store/useApprovalStore', () => ({
  default: { getState: () => ({ openApproval: mocks.openApproval }) },
}));

import ApprovalDeepLinkInitializer from '../approval-deep-link-initializer';

const pending = (approvalId: string, taskId?: string): ApprovalPayload => ({
  approval_id: approvalId,
  user_id: 'local-user',
  action_type: 'external_agent_permission',
  status: 'PENDING',
  severity: 'high',
  task_id: taskId,
  payload: { agent: 'claude-code', kind: 'execute', command: 'make test' },
});

describe('ApprovalDeepLinkInitializer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.pathname = '/projects';
    mocks.matches = [];
    mocks.searchParams = new URLSearchParams({ approval: 'task-ap-1', tab: 'tasks' });
    mocks.fetchPendingApprovals.mockResolvedValue([pending('other'), pending('task-ap-1', 'task-1')]);
  });

  it('opens the named task approval from a desktop non-chat route and strips only the approval param after loading', async () => {
    const { rerender } = render(<ApprovalDeepLinkInitializer />);

    await waitFor(() => expect(mocks.openApproval).toHaveBeenCalledTimes(1));
    expect(mocks.openApproval).toHaveBeenCalledWith(pending('task-ap-1', 'task-1'));
    expect(mocks.replace).toHaveBeenCalledExactlyOnceWith('/projects?tab=tasks', { scroll: false });

    rerender(<ApprovalDeepLinkInitializer />);
    expect(mocks.fetchPendingApprovals).toHaveBeenCalledTimes(1);
  });

  it('keeps the URL untouched when loading fails, e.g. 401 before login', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    mocks.fetchPendingApprovals.mockRejectedValueOnce(new Error('401 unauthorized'));
    const view = render(<ApprovalDeepLinkInitializer />);

    await waitFor(() => expect(warn).toHaveBeenCalled());
    expect(mocks.replace).not.toHaveBeenCalled();
    expect(mocks.openApproval).not.toHaveBeenCalled();

    // A later render after auth can retry the preserved link.
    mocks.fetchPendingApprovals.mockResolvedValueOnce([pending('task-ap-1', 'task-1')]);
    view.rerender(<ApprovalDeepLinkInitializer />);
    await waitFor(() => expect(mocks.openApproval).toHaveBeenCalledTimes(1));
    expect(mocks.replace).toHaveBeenCalledWith('/projects?tab=tasks', { scroll: false });
    warn.mockRestore();
  });

  it('skips the paired-phone surface, auth pages and chat routes so their own deep-link handling keeps the URL', () => {
    for (const [pathname, matches] of [
      ['/mobile', []],
      ['/mobile/status/session-1', []],
      ['/auth/login', []],
      ['/session-1', [{ handle: { localeChat: true }, params: { chatId: 'session-1' } }]],
    ] as const) {
      mocks.pathname = pathname;
      mocks.matches = [...matches];
      const { unmount } = render(<ApprovalDeepLinkInitializer />);
      expect(mocks.fetchPendingApprovals).not.toHaveBeenCalled();
      expect(mocks.replace).not.toHaveBeenCalled();
      unmount();
    }
  });

  it('opens nothing when the approved record was already settled, and cleans the address', async () => {
    mocks.fetchPendingApprovals.mockResolvedValue([pending('other')]);
    render(<ApprovalDeepLinkInitializer />);

    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith('/projects?tab=tasks', { scroll: false }));
    expect(mocks.fetchPendingApprovals).toHaveBeenCalledTimes(1);
    expect(mocks.openApproval).not.toHaveBeenCalled();
  });

  it('can open the same approval link again after the address was cleaned', async () => {
    const { rerender } = render(<ApprovalDeepLinkInitializer />);
    await waitFor(() => expect(mocks.openApproval).toHaveBeenCalledTimes(1));

    mocks.searchParams = new URLSearchParams();
    rerender(<ApprovalDeepLinkInitializer />);
    mocks.searchParams = new URLSearchParams({ approval: 'task-ap-1' });
    rerender(<ApprovalDeepLinkInitializer />);

    await waitFor(() => expect(mocks.openApproval).toHaveBeenCalledTimes(2));
  });
});
