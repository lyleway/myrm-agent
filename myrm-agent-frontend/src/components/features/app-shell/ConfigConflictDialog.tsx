
import { GitCompareArrows } from 'lucide-react';
import { sortKeys } from '@/services/config/configFingerprint';
import { TextDiffViewer } from '@/lib/diff/TextDiffViewer';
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

export interface ConfigConflictData {
  configKey: string;
  configLabel: string;
  serverVersion: string;
  localVersion: string;
  deviceId?: string;
  localValue?: unknown;
  serverValue?: unknown;
}

interface ConfigConflictDialogProps {
  open: boolean;
  conflict: ConfigConflictData | null;
  onKeepLocal: () => void;
  onUseServer: () => void;
  t: (key: string, params?: Record<string, string>) => string;
}

/**
 * 配置冲突解决对话框
 *
 * 同步流程遇到只能由用户在本地值与服务端值之间取舍的冲突时弹出（哪些冲突算这种，见 `services/config/_ARCH.md` 的
 * 「冲突消解分级」），用户在「保留本地」与「采用服务端」之间二选一。
 * 同步流程在等这个决定，所以对话框只能由两个按钮关闭：Esc 与点击遮罩都不会关闭它。
 */
export const ConfigConflictDialog = ({ open, conflict, onKeepLocal, onUseServer, t }: ConfigConflictDialogProps) => {
  const oldCode = conflict?.serverValue ? JSON.stringify(sortKeys(conflict.serverValue), null, 2) : '';
  const newCode = conflict?.localValue ? JSON.stringify(sortKeys(conflict.localValue), null, 2) : '';
  const showDiff = !!(conflict?.serverValue && conflict?.localValue);

  return (
    <AlertDialog open={open}>
      <AlertDialogContent className="sm:max-w-[700px] max-h-[90vh] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2 text-amber-600 dark:text-amber-500">
            <GitCompareArrows size={20} />
            {t('title')}
          </AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="text-base pt-2 space-y-3">
              <div className="font-medium text-foreground">
                {t('description', { configLabel: conflict?.configLabel || '' })}
              </div>

              <div className="bg-muted/50 rounded-lg p-3 space-y-2 text-sm">
                <div className="flex items-center justify-between">
                  <span className="text-muted-foreground">{t('serverVersion')}:</span>
                  <code className="bg-background px-2 py-0.5 rounded text-xs font-mono">
                    {conflict?.serverVersion || ''}
                  </code>
                </div>

                <div className="flex items-center justify-between">
                  <span className="text-muted-foreground">{t('localVersion')}:</span>
                  <code className="bg-background px-2 py-0.5 rounded text-xs font-mono">
                    {conflict?.localVersion || ''}
                  </code>
                </div>

                {conflict?.deviceId && (
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">{t('device')}:</span>
                    <span className="font-medium">{conflict.deviceId}</span>
                  </div>
                )}
              </div>

              {showDiff && (
                <div className="mt-4 border rounded-md overflow-hidden text-xs">
                  <div className="bg-muted px-3 py-2 border-b flex justify-between font-medium">
                    <span className="text-red-500">{t('serverVersion')}</span>
                    <span className="text-green-500">{t('localVersion')}</span>
                  </div>
                  <TextDiffViewer oldValue={oldCode} newValue={newCode} filePath="config.json" maxHeight={300} />
                </div>
              )}

              <div className="text-sm text-muted-foreground pt-2">
                {t('keepLocalDesc')} <span className="font-semibold">({t('keepLocal')})</span>
                <br />
                {t('useServerDesc')} <span className="font-semibold">({t('useServer')})</span>
              </div>
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>

        <AlertDialogFooter className="sm:space-x-2">
          <AlertDialogCancel onClick={onUseServer} className="transition-all duration-200 hover:scale-105">
            {t('useServer')}
          </AlertDialogCancel>
          <AlertDialogAction
            onClick={onKeepLocal}
            className={cn(
              'bg-primary text-primary-foreground hover:bg-primary/90',
              'transition-all duration-200 hover:scale-105 hover:shadow-md',
            )}
          >
            {t('keepLocal')}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
};

export default ConfigConflictDialog;
