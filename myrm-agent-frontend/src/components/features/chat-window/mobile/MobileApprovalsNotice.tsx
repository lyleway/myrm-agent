'use client';

/**
 * [INPUT]
 * - next-intl::useTranslations (POS: the mobile command strings)
 * - @/components/primitives/button::Button (POS: the control that brings the drawer back)
 * - @/hooks/approval/useMobileChatApprovals::MobileChatApprovalSync (POS: what the phone cannot decide itself, and what
 *   waits behind a hidden drawer)
 *
 * [OUTPUT]
 * - MobileApprovalsNotice: lines telling the person which approvals of the chat wait, with a way back to the drawer,
 *   or that the session ended
 *
 * [POS]
 * Shown under the status board's approvals, so a phone never looks like it has nothing pending when the computer does.
 */

import { useTranslations } from 'next-intl';

import { Button } from '@/components/primitives/button';
import type { MobileChatApprovalSync } from '@/hooks/approval/useMobileChatApprovals';

export function MobileApprovalsNotice({
  desktopOnly,
  sessionEnded,
  waitingWhileHidden,
  reopenDrawer,
}: MobileChatApprovalSync) {
  const t = useTranslations('agent.mobileCommand');
  if (sessionEnded) {
    return <p className="text-sm text-muted-foreground">{t('approvalsSessionEnded')}</p>;
  }
  if (waitingWhileHidden === 0 && desktopOnly === 0) {
    return null;
  }
  return (
    <div className="flex flex-col gap-2">
      {waitingWhileHidden > 0 && (
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm text-muted-foreground">{t('approvalsWaitingHere', { count: waitingWhileHidden })}</p>
          <Button
            type="button"
            size="sm"
            variant="default"
            className="h-7 px-2.5 text-xs font-medium rounded-lg shrink-0"
            onClick={reopenDrawer}
          >
            {t('approvalsReview')}
          </Button>
        </div>
      )}
      {desktopOnly > 0 && (
        <p className="text-sm text-muted-foreground">{t('approvalsDesktopOnly', { count: desktopOnly })}</p>
      )}
    </div>
  );
}
