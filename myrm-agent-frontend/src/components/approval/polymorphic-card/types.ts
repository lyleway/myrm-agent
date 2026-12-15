import type { ToolApprovalResolveExtra } from '@/lib/approval/approvalDecision';

export type DrawerDecisionAction = 'approve' | 'reject';

/** Resolves the approval; `extra` carries the grant and guidance fields of the decision. */
export type ApprovalResolveHandler = (
  action: DrawerDecisionAction,
  comment?: string,
  edited_payload?: Record<string, unknown>,
  extra?: ToolApprovalResolveExtra,
) => Promise<void>;
