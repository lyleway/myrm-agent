'use client';

import { useCallback, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Textarea } from '@/components/primitives/textarea';
import type { ApprovalPayload } from '@/store/useApprovalStore';
import { DestructiveConfirmationBanner } from '@/components/approval/DestructiveConfirmationBanner';
import { ApprovalActions } from './polymorphic-card/ApprovalActions';
import {
  AutoModeSuspendedBanner,
  SmartDeniedBanner,
  SociallyIrreversibleBanner,
  SpendProtectionBanner,
} from './polymorphic-card/ApprovalBanners';
import { ApprovalContent } from './polymorphic-card/ApprovalContent';
import { ExternalAgentRuleDialog } from './polymorphic-card/ExternalAgentRuleDialog';
import { ApprovalMetaBar } from './polymorphic-card/ApprovalMetaBar';
import { deriveApprovalFlags } from './polymorphic-card/approvalFlags';
import type { ApprovalResolveHandler } from './polymorphic-card/types';

interface PolymorphicApprovalCardProps {
  approval: ApprovalPayload;
  onResolve: ApprovalResolveHandler;
  isSubmitting: boolean;
  /** A paired phone gives the decision alone: no note and no standing rule, which its route refuses. */
  decisionOnly?: boolean;
}

/** One pending approval: the review that fits its action type, a comment, and the decision (approve, reject, or an external agent's standing rule). */
export function PolymorphicApprovalCard({
  approval,
  onResolve,
  isSubmitting,
  decisionOnly = false,
}: PolymorphicApprovalCardProps) {
  const t = useTranslations('toolApproval');

  const [comment, setComment] = useState('');
  const [showRuleDialog, setShowRuleDialog] = useState(false);
  const [editedArgs, setEditedArgs] = useState<string>(() => {
    if (approval.action_type === 'tool_clarification') {
      return JSON.stringify(approval.payload?.content || {}, null, 2);
    }
    return '';
  });
  const [destructiveConfirmed, setDestructiveConfirmed] = useState(false);
  // An external agent's request offers "always allow" only when it qualifies for a standing rule.
  const ruleOffer = approval.action_type === 'external_agent_permission' ? approval.payload?.ruleOffer : undefined;
  const flags = useMemo(() => deriveApprovalFlags(approval.payload), [approval.payload]);

  const handleConfirmRule = useCallback(async () => {
    setShowRuleDialog(false);
    await onResolve('approve', comment, undefined, { allow_always: true });
  }, [comment, onResolve]);

  const subagentTaskId = approval.payload?.subagent_task_id || approval.subagent_task_id;

  return (
    <div className="space-y-6" data-subagent-task-id={subagentTaskId}>
      <ApprovalMetaBar chatId={approval.chat_id} expiresAt={approval.expires_at} />

      <ApprovalContent approval={approval} editedArgs={editedArgs} onEditedArgsChange={setEditedArgs} />

      {flags.spendConfig && <SpendProtectionBanner spendConfig={flags.spendConfig} />}

      {flags.autoModeSuspendedBreach && (
        <AutoModeSuspendedBanner autoModeSuspendedBreach={flags.autoModeSuspendedBreach} />
      )}

      {flags.isIrreversibleDestructive && (
        <DestructiveConfirmationBanner
          blastRadius={flags.destructiveBlastRadius}
          snapshotId={flags.destructiveSnapshotId}
          onConfirmationChange={setDestructiveConfirmed}
          disabled={isSubmitting}
        />
      )}

      {flags.isSociallyIrreversible && <SociallyIrreversibleBanner />}

      {flags.hasAnySmartDenied && <SmartDeniedBanner />}

      {!decisionOnly && (
        <div className="space-y-2">
          <label htmlFor={`comment-${approval.approval_id}`} className="text-sm font-medium">
            {t('commentsOptional')}
          </label>
          <Textarea
            id={`comment-${approval.approval_id}`}
            placeholder={t('addCommentPlaceholder')}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            rows={3}
          />
        </div>
      )}

      <ApprovalActions
        approval={approval}
        comment={comment}
        editedArgs={editedArgs}
        flags={flags}
        destructiveConfirmed={destructiveConfirmed}
        isSubmitting={isSubmitting}
        canAllowAlways={!decisionOnly && ruleOffer !== undefined}
        onResolve={onResolve}
        onAllowAlways={() => setShowRuleDialog(true)}
      />

      {ruleOffer && !decisionOnly && (
        <ExternalAgentRuleDialog
          open={showRuleDialog}
          onOpenChange={setShowRuleDialog}
          agent={approval.payload?.agent ?? ''}
          offer={ruleOffer}
          onConfirm={() => void handleConfirmRule()}
          isLoading={isSubmitting}
        />
      )}
    </div>
  );
}
