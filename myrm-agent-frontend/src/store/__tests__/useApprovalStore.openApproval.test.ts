import { beforeEach, describe, expect, it } from 'vitest';

import useApprovalStore, { type ApprovalPayload } from '@/store/useApprovalStore';

const approval = (approvalId: string): ApprovalPayload => ({
  approval_id: approvalId,
  user_id: 'local-user',
  action_type: 'external_agent_permission',
  status: 'PENDING',
  severity: 'high',
  task_id: 'task-1',
  payload: { agent: 'claude-code', kind: 'execute', command: 'make test' },
});

describe('useApprovalStore.openApproval', () => {
  beforeEach(() => {
    useApprovalStore.setState({ isOpen: false, queue: [] });
  });

  it('reopens a hidden drawer when the same queued approval is opened again', () => {
    useApprovalStore.getState().openApproval(approval('ap-1'));
    useApprovalStore.getState().hideDrawer();
    expect(useApprovalStore.getState().isOpen).toBe(false);

    useApprovalStore.getState().openApproval(approval('ap-1'));

    expect(useApprovalStore.getState().isOpen).toBe(true);
    expect(useApprovalStore.getState().queue).toHaveLength(1);
  });

  it('does not duplicate an already open queued approval', () => {
    useApprovalStore.getState().openApproval(approval('ap-1'));
    useApprovalStore.getState().openApproval(approval('ap-1'));

    expect(useApprovalStore.getState().queue).toHaveLength(1);
    expect(useApprovalStore.getState().isOpen).toBe(true);
  });
});
