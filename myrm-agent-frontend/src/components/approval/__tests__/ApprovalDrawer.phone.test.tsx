'use client';

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApprovalDrawer } from '../ApprovalDrawer';
import type { ApprovalPayload } from '@/store/useApprovalStore';

/**
 * A paired phone shows and decides only the external agent requests of its chat: the drawer's queue is filtered to them,
 * its cards carry no note and no standing allow, and a decision goes to the chat's route with the decision alone.
 */

const { resolveApproval, resumeDrawerApprovalStream } = vi.hoisted(() => ({
  resolveApproval: vi.fn(async () => 'decided' as const),
  resumeDrawerApprovalStream: vi.fn(async () => undefined),
}));

vi.mock('next-intl', () => ({
  useTranslations: (namespace: string) => (key: string) => `${namespace}.${key}`,
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: vi.fn() }),
}));

vi.mock('@/lib/approval/resumeDrawerApprovalStream', () => ({ resumeDrawerApprovalStream }));

vi.mock('@/lib/utils/toast', () => ({ toast: { error: vi.fn(), warning: vi.fn(), success: vi.fn(), info: vi.fn() } }));

vi.mock('@/services/approvals', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/approvals')>()),
  resolveApproval,
}));

const queue: ApprovalPayload[] = [];

const drawerState = {
  isOpen: true,
  queue,
  closeApproval: vi.fn(),
  closeApprovals: vi.fn(),
  hideDrawer: vi.fn(),
};

vi.mock('@/store/useApprovalStore', () => ({
  default: Object.assign(() => drawerState, { getState: () => drawerState }),
}));

const permission = (approvalId: string, payload: ApprovalPayload['payload'] = {}): ApprovalPayload => ({
  approval_id: approvalId,
  user_id: 'user-1',
  action_type: 'external_agent_permission',
  status: 'PENDING',
  severity: 'high',
  chat_id: 'chat-1',
  reason: 'claude-code: Bash',
  payload: { agent: 'claude-code', kind: 'execute', command: 'make test', ...payload },
});

const OFFERING = permission('perm-offer', {
  ruleOffer: { kind: 'execute', label: 'make test', ttlSeconds: 28_800 },
});

const DOM_APPROVAL: ApprovalPayload = {
  approval_id: 'dom-1',
  user_id: 'user-1',
  action_type: 'high_risk_dom_action',
  status: 'PENDING',
  severity: 'critical',
  chat_id: 'chat-1',
  payload: {
    tool_input: { action: 'evaluate', expression: 'document.forms[0].submit()' },
    reason: 'mutating JS',
  },
};

const seed = (...approvals: ApprovalPayload[]): void => {
  queue.length = 0;
  queue.push(...approvals);
};

const setPath = (pathname: string): void => {
  window.history.replaceState(null, '', pathname);
};

beforeEach(() => {
  setPath('/mobile/status/chat-1');
  resolveApproval.mockClear();
  resumeDrawerApprovalStream.mockClear();
  drawerState.closeApproval.mockClear();
});

afterEach(() => {
  setPath('/');
});

describe('ApprovalDrawer on a paired phone', () => {
  it('shows only the external agent requests it can decide, and titles the drawer for one of them', async () => {
    seed(permission('perm-1'), DOM_APPROVAL);
    render(<ApprovalDrawer />);

    expect(await screen.findByText('toolApproval.externalAgentPermission.drawerTitle')).toBeInTheDocument();
    expect(screen.queryByText('toolApproval.batchTitle')).not.toBeInTheDocument();
  });

  it('offers no batch buttons, even when several requests wait', async () => {
    seed(permission('perm-1'), permission('perm-2'));
    render(<ApprovalDrawer />);

    expect(await screen.findByText('toolApproval.batchTitle')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'toolApproval.approveAll' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'toolApproval.rejectAll' })).not.toBeInTheDocument();
  });

  it('gives a card no note field and no standing allow, though the request offers a rule', async () => {
    seed(OFFERING);
    render(<ApprovalDrawer />);

    await screen.findByRole('button', { name: 'toolApproval.approve' });
    expect(screen.queryByPlaceholderText('toolApproval.addCommentPlaceholder')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'toolApproval.allowAlways' })).not.toBeInTheDocument();
  });

  it('approves a request with the decision alone, to its chat, and closes its card', async () => {
    seed(OFFERING);
    render(<ApprovalDrawer />);

    await userEvent.click(await screen.findByRole('button', { name: 'toolApproval.approve' }));

    await waitFor(() => expect(resolveApproval).toHaveBeenCalledTimes(1));
    expect(resolveApproval).toHaveBeenCalledExactlyOnceWith(
      'perm-offer',
      expect.objectContaining({ decision: 'approve' }),
      'chat-1',
    );
    expect(resumeDrawerApprovalStream).not.toHaveBeenCalled();
    expect(drawerState.closeApproval).toHaveBeenCalledWith('perm-offer');
  });

  it('rejects a request the same way', async () => {
    seed(permission('perm-1'));
    render(<ApprovalDrawer />);

    await userEvent.click(await screen.findByRole('button', { name: 'toolApproval.reject' }));

    await waitFor(() => expect(resolveApproval).toHaveBeenCalledTimes(1));
    expect(resolveApproval).toHaveBeenCalledExactlyOnceWith(
      'perm-1',
      expect.objectContaining({ decision: 'reject' }),
      'chat-1',
    );
  });

  it('renders nothing when only requests it cannot decide are waiting', () => {
    seed(DOM_APPROVAL);
    const { container } = render(<ApprovalDrawer />);

    expect(container).toBeEmptyDOMElement();
  });
});

describe('ApprovalDrawer on the desktop', () => {
  it('shows every request, with the batch buttons and a note field on each card', async () => {
    setPath('/');
    seed(permission('perm-1'), DOM_APPROVAL);
    render(<ApprovalDrawer />);

    expect(await screen.findByRole('button', { name: 'toolApproval.approveAll' })).toBeInTheDocument();
    expect(screen.getAllByPlaceholderText('toolApproval.addCommentPlaceholder')).toHaveLength(2);
  });
});
