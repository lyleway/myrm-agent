'use client';

import React, { useState } from 'react';
import { useTranslations } from 'next-intl';
import useApprovalStore from '@/store/useApprovalStore';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/primitives/sheet';
import { PolymorphicApprovalCard } from './PolymorphicApprovalCard';
import { BatchHighRiskConfirmDialog } from './BatchHighRiskConfirmDialog';
import { Button } from '@/components/primitives/button';
import { toast } from '@/lib/utils/toast';
import { API_BASE_URL } from '@/lib/api';
import { isMobileRemoteSurface } from '@/lib/mobileRemote';
import type { ToolApprovalResolveExtra } from '@/lib/approval/approvalDecision';
import { shouldResumeDrawerApproval } from '@/lib/approval/buildDrawerResumeValue';
import { resumeDrawerApprovalStream } from '@/lib/approval/resumeDrawerApprovalStream';
import { MOBILE_DECIDABLE_ACTION_TYPES, resolveApproval } from '@/services/approvals';
import { isRiskHeldError } from '@/services/riskHeldToast';
import { ApprovalAlreadyResolvedError } from '@/store/chat/streamErrors';
import { classifyBatchApprovalRisk, type BatchRiskReport } from '@/lib/approval/batchRisk';

export function ApprovalDrawer() {
  const tNotifications = useTranslations('notifications');
  const tToolApproval = useTranslations('toolApproval');
  const { isOpen, queue: storeQueue, closeApproval, closeApprovals, hideDrawer } = useApprovalStore();
  // A paired phone shows and decides only what its own route can settle; the rest waits for the computer.
  const onPhone = isMobileRemoteSurface();
  const queue = onPhone ? storeQueue.filter((item) => MOBILE_DECIDABLE_ACTION_TYPES.has(item.action_type)) : storeQueue;
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [pendingRiskReport, setPendingRiskReport] = useState<BatchRiskReport | null>(null);
  const [isHighRiskDialogOpen, setIsHighRiskDialogOpen] = useState(false);

  const handleResolve = async (
    action: 'approve' | 'reject',
    approvalId: string,
    comment?: string,
    edited_payload?: Record<string, unknown>,
    extra?: ToolApprovalResolveExtra,
  ) => {
    const approval = queue.find((item) => item.approval_id === approvalId);
    setIsSubmitting(true);
    try {
      if (approval && shouldResumeDrawerApproval(approval.action_type)) {
        await resumeDrawerApprovalStream(
          approval,
          action,
          {
            ...extra,
            // A note on an approval rides `guidance`; `feedback` is read only as a rejection reason,
            // so sending an approval note there would reach nobody.
            ...(action === 'reject' ? { feedback: extra?.feedback ?? comment } : { guidance: extra?.guidance }),
          },
          tToolApproval('resumeError'),
        );
      }

      const outcome = await resolveApproval(
        approvalId,
        {
          decision: action === 'reject' ? 'reject' : 'approve',
          comment,
          edited_payload,
          allow_always: extra?.allow_always,
          action_digest: extra?.action_digest || extra?.actionDigest,
        },
        approval?.chat_id,
      );
      if (outcome === 'rule-refused') {
        // The request was not decided: it stays open, and the person can still allow it once.
        toast.warning(tToolApproval('externalAgentPermission.rule.remote'));
        return;
      }

      closeApproval(approvalId);
    } catch (error) {
      console.error('Error resolving approval:', error);
      if (error instanceof ApprovalAlreadyResolvedError) {
        toast.warning(tToolApproval('approvalAlreadyHandled'));
        closeApproval(approvalId);
      } else if (!isRiskHeldError(error)) {
        // A reason a risk rule holds has its notice already; the approval stays open with the reason in its card.
        toast.error(tToolApproval('resolveError'));
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const executeBatchResolve = async (
    action: 'approve' | 'reject',
    options?: { confirmHighRisk?: boolean; safeOnly?: boolean; targetIds?: string[] },
  ) => {
    setIsSubmitting(true);
    try {
      let targetIds = options?.targetIds;
      if (!targetIds) {
        if (options?.safeOnly && pendingRiskReport) {
          targetIds = pendingRiskReport.safeItemIds;
        } else {
          targetIds = queue.map((a) => a.approval_id);
        }
      }

      const targetApprovals = queue.filter((item) => targetIds.includes(item.approval_id));

      const resumableApprovals = targetApprovals.filter((item) => shouldResumeDrawerApproval(item.action_type));
      for (const approval of resumableApprovals) {
        await resumeDrawerApprovalStream(
          approval,
          action,
          action === 'reject' ? { feedback: 'Batch rejected by user' } : undefined,
          tToolApproval('resumeError'),
        );
      }

      const response = await fetch(`${API_BASE_URL}/approvals/batch-resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          approval_ids: targetIds,
          decision: action,
          confirm_high_risk: options?.confirmHighRisk ?? false,
          safe_only: options?.safeOnly ?? false,
        }),
      });

      if (!response.ok) {
        if (response.status === 409) {
          const errorData = await response.json().catch(() => ({}));
          const report = classifyBatchApprovalRisk(queue);
          setPendingRiskReport(report);
          setIsHighRiskDialogOpen(true);
          return;
        }
        throw new Error(`Failed to batch resolve approvals: ${response.status}`);
      }

      const data = await response.json().catch(() => ({}));
      const resolvedIds =
        data && Array.isArray(data.resolved_ids)
          ? data.resolved_ids
          : data && Array.isArray(data.approvals)
            ? data.approvals
                .map((a: { id?: string; approval_id?: string }) => a.id || a.approval_id || '')
                .filter(Boolean)
            : targetIds;
      closeApprovals(resolvedIds);
      setIsHighRiskDialogOpen(false);
      setPendingRiskReport(null);
    } catch (error) {
      console.error('Error batch resolving approvals:', error);
      if (error instanceof ApprovalAlreadyResolvedError) {
        toast.warning(tToolApproval('approvalAlreadyHandled'));
        const approvalIds = queue.map((a) => a.approval_id);
        closeApprovals(approvalIds);
      } else {
        toast.error(tToolApproval('resolveError'));
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleBatchResolve = async (action: 'approve' | 'reject') => {
    if (action === 'approve') {
      const report = classifyBatchApprovalRisk(queue);
      if (report.hasHighRisk) {
        setPendingRiskReport(report);
        setIsHighRiskDialogOpen(true);
        return;
      }
    }
    await executeBatchResolve(action);
  };

  if (queue.length === 0) {
    return null;
  }

  return (
    <Sheet open={isOpen} onOpenChange={(open) => !open && hideDrawer()}>
      <SheetContent side="bottom" hideCloseButton className="max-h-[85vh] p-0">
        <div className="mx-auto w-full max-w-2xl px-4 pb-8 pt-4 flex flex-col gap-4 overflow-y-auto">
          <SheetHeader className="px-0 flex flex-row items-center justify-between">
            <div>
              <SheetTitle>
                {queue.length > 1
                  ? tToolApproval('batchTitle', { count: queue.length })
                  : queue[0]?.action_type === 'external_agent_permission'
                    ? tToolApproval('externalAgentPermission.drawerTitle')
                    : tNotifications('approvalRequired', { actionType: queue[0]?.action_type || '' })}
              </SheetTitle>
              <SheetDescription>
                {queue.length > 1
                  ? tNotifications('multipleApprovalsDescription')
                  : queue[0]?.reason || tNotifications('goToApproval')}
              </SheetDescription>
            </div>
            {queue.length > 1 && !onPhone && (
              <div className="flex gap-2">
                <Button variant="outline" onClick={() => handleBatchResolve('reject')} disabled={isSubmitting}>
                  {tToolApproval('rejectAll')}
                </Button>
                <Button onClick={() => handleBatchResolve('approve')} disabled={isSubmitting}>
                  {tToolApproval('approveAll')}
                </Button>
              </div>
            )}
          </SheetHeader>

          <div className="flex flex-col gap-4">
            {queue.map((approval) => (
              <PolymorphicApprovalCard
                key={approval.approval_id}
                approval={approval}
                onResolve={(action, comment, edited_payload, extra) =>
                  handleResolve(action, approval.approval_id, comment, edited_payload, extra)
                }
                isSubmitting={isSubmitting}
                decisionOnly={onPhone}
              />
            ))}
          </div>
        </div>
      </SheetContent>

      <BatchHighRiskConfirmDialog
        open={isHighRiskDialogOpen}
        onOpenChange={setIsHighRiskDialogOpen}
        report={pendingRiskReport}
        isSubmitting={isSubmitting}
        onConfirmAll={() => executeBatchResolve('approve', { confirmHighRisk: true })}
        onApproveSafeOnly={() =>
          executeBatchResolve('approve', {
            safeOnly: true,
            targetIds: pendingRiskReport?.safeItemIds ?? [],
          })
        }
      />
    </Sheet>
  );
}
