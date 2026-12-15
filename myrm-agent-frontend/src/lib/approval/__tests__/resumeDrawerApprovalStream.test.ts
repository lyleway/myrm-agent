import { describe, expect, it, vi, beforeEach } from 'vitest';

import { resumeDrawerApprovalStream } from '@/lib/approval/resumeDrawerApprovalStream';
import type { ApprovalPayload } from '@/store/useApprovalStore';

const resumeApprovalStreamMock = vi.hoisted(() => vi.fn().mockResolvedValue(undefined));

vi.mock('@/lib/approval/resumeApprovalStream', () => ({
  resumeApprovalStream: resumeApprovalStreamMock,
}));

vi.mock('@/store/useChatStore', () => ({
  default: {
    getState: () => ({ chatId: 'chat-1', actionMode: 'agent' }),
  },
}));

describe('resumeDrawerApprovalStream', () => {
  beforeEach(() => {
    resumeApprovalStreamMock.mockClear();
  });

  it('forwards allow_always into resume decisions', async () => {
    const approval: ApprovalPayload = {
      approval_id: 'approval-1',
      user_id: 'user-1',
      action_type: 'subagent_approval',
      status: 'PENDING',
      severity: 'warning',
      chat_id: 'chat-1',
      payload: {},
    };

    await resumeDrawerApprovalStream(
      approval,
      'approve',
      { allow_always: { tool: true }, feedback: 'ok' },
      'resume failed',
    );

    expect(resumeApprovalStreamMock).toHaveBeenCalledTimes(1);
    expect(resumeApprovalStreamMock.mock.calls[0]?.[0]).toMatchObject({
      requestId: 'approval-1',
      toolName: 'subagent_approval',
      toolInput: {},
      chatId: 'chat-1',
    });
    const resumeValue = resumeApprovalStreamMock.mock.calls[0]?.[1] as {
      decisions: Array<{ extensions: { allowAlways: { tool: boolean } } }>;
    };
    expect(resumeValue.decisions).toHaveLength(1);
    expect(resumeValue.decisions[0]?.extensions.allowAlways).toEqual({ tool: true });
  });

  it('forwards high_risk_dom semantic decision payload', async () => {
    const approval: ApprovalPayload = {
      approval_id: 'dom-1',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      chat_id: 'chat-dom',
      payload: {
        tool_input: { action: 'evaluate', expression: 'document.forms[0].submit()' },
      },
    };

    await resumeDrawerApprovalStream(approval, 'approve', undefined, 'resume failed');

    expect(resumeApprovalStreamMock).toHaveBeenCalledTimes(1);
    expect(resumeApprovalStreamMock.mock.calls[0]?.[1]).toEqual({ decision: 'approve' });
  });

  it('skips resume when chat_id is missing', async () => {
    await resumeDrawerApprovalStream(
      {
        approval_id: 'approval-2',
        user_id: 'user-1',
        action_type: 'subagent_approval',
        status: 'PENDING',
        severity: 'warning',
        payload: {},
      },
      'approve',
      undefined,
      'resume failed',
    );

    expect(resumeApprovalStreamMock).not.toHaveBeenCalled();
  });
});
