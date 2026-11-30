'use client';

import { memo } from 'react';
import { useTranslations } from 'next-intl';
import { MessagesSquare } from 'lucide-react';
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
import { cn } from '@/lib/utils/classnameUtils';

interface ExternalHistoryConsentDialogProps {
  open: boolean;
  /** The external agent just picked, kept after the dialog closes so its name does not vanish during the exit animation. */
  agent: string;
  onShare: (agent: string) => void;
  onKeepSeparate: (agent: string) => void;
  onCancel: () => void;
}

const BUTTON = 'rounded-full w-full sm:w-auto';

/**
 * 把对话交给外部 Agent 之前的确认
 *
 * 在已经有消息的对话里改选一个外部 Agent 时弹出：共享就把此前的消息文字交给它，不共享则它从你接下来发送的内容开始。
 * 这是数据的新去向，所以必须由人明确选择；Esc 或「取消」不改变任何选择。
 */
const ExternalHistoryConsentDialog = memo(
  ({ open, agent, onShare, onKeepSeparate, onCancel }: ExternalHistoryConsentDialogProps) => {
    const t = useTranslations('agent.configPanel');
    const tCommon = useTranslations('common');

    return (
      <AlertDialog open={open} onOpenChange={(next) => !next && onCancel()}>
        <AlertDialogContent className="sm:max-w-md rounded-2xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-3">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">
                <MessagesSquare size={18} aria-hidden />
              </span>
              <span className="min-w-0 break-words">{t('directDelegateShareTitle', { agent })}</span>
            </AlertDialogTitle>
            <AlertDialogDescription className="pt-1 leading-relaxed">
              {t('directDelegateShareBody', { agent })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="gap-2 sm:gap-0">
            <AlertDialogCancel className={cn(BUTTON, 'mt-0')}>{tCommon('cancel')}</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => onKeepSeparate(agent)}
              className={cn(BUTTON, 'bg-secondary text-secondary-foreground hover:bg-secondary/80')}
            >
              {t('directDelegateKeepSeparate')}
            </AlertDialogAction>
            <AlertDialogAction onClick={() => onShare(agent)} className={BUTTON}>
              {t('directDelegateShare')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    );
  },
);
ExternalHistoryConsentDialog.displayName = 'ExternalHistoryConsentDialog';

export default ExternalHistoryConsentDialog;
