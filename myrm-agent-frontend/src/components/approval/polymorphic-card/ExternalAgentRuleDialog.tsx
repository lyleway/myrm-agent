'use client';

import { useTranslations } from 'next-intl';
import { ShieldCheck } from 'lucide-react';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/primitives/alert-dialog';
import type { RuleOffer } from '@/lib/approval/externalAgentPermission';

interface ExternalAgentRuleDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agent: string;
  offer: RuleOffer;
  onConfirm: () => void;
  isLoading: boolean;
}

/**
 * Asks the person to confirm a standing allow before it is given: exactly what it covers, what it never covers, and that it
 * stays in this chat, lasts a few hours, and can be taken back.
 */
export function ExternalAgentRuleDialog({
  open,
  onOpenChange,
  agent,
  offer,
  onConfirm,
  isLoading,
}: ExternalAgentRuleDialogProps) {
  const t = useTranslations('toolApproval.externalAgentPermission.rule');
  const tApproval = useTranslations('toolApproval');
  const isCommand = offer.kind === 'execute';
  const hours = Math.max(1, Math.round(offer.ttlSeconds / 3600));

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 shrink-0 text-amber-500" aria-hidden="true" />
            {t('title')}
          </AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="space-y-3 text-sm text-muted-foreground">
              <p>{t(isCommand ? 'executeIntro' : 'editIntro', { agent })}</p>
              <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-xl bg-muted p-3 font-mono text-xs text-foreground">
                {offer.label}
              </pre>
              <ul className="list-inside list-disc space-y-1 text-xs">
                <li>{t(isCommand ? 'limitExecute' : 'limitEdit')}</li>
                <li>{t('limitScope', { agent, hours })}</li>
              </ul>
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={isLoading}>{tApproval('cancel')}</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm} disabled={isLoading} className="bg-amber-600 hover:bg-amber-700">
            {t('confirm')}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
