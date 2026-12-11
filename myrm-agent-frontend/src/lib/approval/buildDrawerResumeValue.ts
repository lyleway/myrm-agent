/**
 * [INPUT]
 * - store/useApprovalStore::ApprovalPayload (POS: 全局 Drawer 审批队列契约)
 * - approvalDecision::buildApprovalDecision (POS: LangGraph decision 构建)
 *
 * [OUTPUT]
 * - shouldResumeDrawerApproval(), buildDrawerResumeValue(approve|reject)
 *
 * [POS]
 * Resume payload builder for ApprovalDrawer HITL (subagent approval record, high-risk action,
 * batch cost).
 */

import type { ApprovalPayload } from '@/store/useApprovalStore';
import {
  buildApprovalDecision,
  type DrawerResumeValue,
  type ToolApprovalResolveExtra,
} from '@/lib/approval/approvalDecision';

const DRAWER_RESUME_ACTION_TYPES = new Set(['subagent_approval', 'high_risk_dom_action', 'batch_cost_approval']);

/** Gates that answer a pause with one decision for the whole request (not one per item). */
const SINGLE_DECISION_ACTION_TYPES = new Set(['high_risk_dom_action', 'batch_cost_approval']);

/** Whether answering this drawer record must also resume the paused agent stream. */
export function shouldResumeDrawerApproval(actionType: string): boolean {
  return DRAWER_RESUME_ACTION_TYPES.has(actionType);
}

/**
 * [INPUT] Drawer approval record + user decision
 * [OUTPUT] LangGraph resume_value: one decision for a gate that answers its pause as a whole, else a one-item decisions list
 * [POS] Resume payload builder for ApprovalDrawer resolve path
 */
export function buildDrawerResumeValue(
  approval: ApprovalPayload,
  action: 'approve' | 'reject',
  extra?: ToolApprovalResolveExtra,
): DrawerResumeValue {
  const decisionType = action === 'reject' ? 'reject' : 'approve';
  const resolveExtra: ToolApprovalResolveExtra = {
    ...extra,
    feedback: extra?.feedback ?? (action === 'reject' ? 'User rejected this action.' : undefined),
  };

  // A note the person wrote belongs on `guidance`, never on `feedback`, when they approve: the
  // harness reads `feedback` on a decision only as a rejection reason, so an approval note sent
  // there reaches nobody. A rejection keeps `feedback` — that is where the reason is read from.
  const note = extra?.guidance?.trim();
  const guidance = action === 'reject' ? undefined : note || undefined;

  if (SINGLE_DECISION_ACTION_TYPES.has(approval.action_type)) {
    return {
      decision: action === 'reject' ? 'reject' : 'approve',
      ...(resolveExtra.feedback ? { feedback: resolveExtra.feedback } : {}),
      ...(guidance ? { guidance } : {}),
    };
  }

  const decisionExtra: ToolApprovalResolveExtra = guidance ? { ...resolveExtra, guidance } : resolveExtra;

  return {
    decisions: [buildApprovalDecision(decisionType, decisionExtra)],
  };
}
