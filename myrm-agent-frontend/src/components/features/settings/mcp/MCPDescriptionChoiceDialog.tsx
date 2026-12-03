import { IconFileText, IconPencil } from '@/components/features/icons/PremiumIcons';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils/classnameUtils';

export function MCPDescriptionChoiceDialog({
  userDescription,
  serverInstructions,
  onConfirm,
  onCancel,
}: {
  userDescription: string;
  serverInstructions: string;
  onConfirm: (desc: string) => void;
  onCancel: () => void;
}) {
  const t = useTranslations('settings');

  return (
    <div className="fixed inset-0 bg-black/30 flex items-center justify-center z-[60] p-4">
      <div className="bg-white dark:bg-background rounded-2xl max-w-lg w-full shadow-xl overflow-hidden">
        <div className="p-5 border-b border-border">
          <h3 className="text-base font-semibold text-foreground">{t('mcpChooseDescription')}</h3>
          <p className="text-xs text-muted-foreground mt-1">{t('mcpChooseDescriptionHint')}</p>
        </div>

        <div className="p-5 space-y-3">
          <button
            onClick={() => onConfirm(serverInstructions)}
            className={cn(
              'w-full text-left p-3.5 rounded-xl border-2 transition-all',
              'hover:border-primary/60 hover:bg-primary/5',
              'border-border bg-card',
            )}
          >
            <div className="flex items-center gap-2 mb-1.5">
              <IconFileText className="w-3.5 h-3.5 text-blue-500 shrink-0" />
              <span className="text-xs font-semibold text-blue-600 dark:text-blue-400">
                {t('mcpOfficialDescription')}
              </span>
            </div>
            <p className="text-sm text-foreground/80 line-clamp-4">{serverInstructions}</p>
          </button>

          <button
            onClick={() => onConfirm(userDescription)}
            className={cn(
              'w-full text-left p-3.5 rounded-xl border-2 transition-all',
              'hover:border-primary/60 hover:bg-primary/5',
              'border-border bg-card',
            )}
          >
            <div className="flex items-center gap-2 mb-1.5">
              <IconPencil className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
              <span className="text-xs font-semibold text-emerald-600 dark:text-emerald-400">
                {t('mcpCustomDescription')}
              </span>
            </div>
            <p className="text-sm text-foreground/80 line-clamp-4">{userDescription}</p>
          </button>
        </div>

        <div className="flex justify-end p-4 border-t border-border bg-muted/20">
          <button
            onClick={onCancel}
            className="px-4 py-2 text-sm text-muted-foreground hover:bg-muted rounded-lg transition-colors"
          >
            {t('mcpCancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
