'use client';

import { Navigation, FileText, Terminal } from 'lucide-react';
import { useLocale, useTranslations } from 'next-intl';
import { translateOrRaw } from '@/lib/i18n/translateOrRaw';
import { formatRelativeTime } from '@/lib/utils/relativeTime';
import { IconStop } from '@/components/features/icons/PremiumIcons';
import { Button } from '@/components/primitives/button';
import { Input } from '@/components/primitives/input';
import { Textarea } from '@/components/primitives/textarea';
import { cn } from '@/lib/utils/classnameUtils';
import type { BackgroundPromptOption, BackgroundTask } from '@/services/background-tasks';
import { STATUS_CONFIG } from './backgroundTasksPanel.constants';

/** What a row can do on its task: the steer and stdin inputs that may be open, and what each button does. */
export interface BackgroundTaskRowActions {
  steerTaskId: string | null;
  shellInputTaskId: string | null;
  steerInput: string;
  shellInput: string;
  onSteerInputChange: (value: string) => void;
  onShellInputChange: (value: string) => void;
  onToggleSteer: (taskId: string) => void;
  onToggleShellInput: (taskId: string) => void;
  onSteer: (taskId: string) => void;
  onShellInputSend: (taskId: string, value?: string) => void;
  onShellInputClose: (taskId: string) => void;
  onPromptOptionSelect: (taskId: string, option: BackgroundPromptOption) => void;
  onCancel: (taskId: string) => void;
  onStopLeftover: (taskId: string) => void;
}

interface BackgroundTaskRowProps extends BackgroundTaskRowActions {
  task: BackgroundTask;
  allowSteer: boolean;
  allowShellInput: boolean;
  onNavigateChat: (chatId: string) => void;
  onViewVaultLog?: (chatId: string, vaultLogRef: string) => void;
}

export function BackgroundTaskRow({
  task,
  allowSteer,
  allowShellInput,
  steerTaskId,
  shellInputTaskId,
  steerInput,
  shellInput,
  onSteerInputChange,
  onShellInputChange,
  onToggleSteer,
  onToggleShellInput,
  onSteer,
  onShellInputSend,
  onShellInputClose,
  onPromptOptionSelect,
  onCancel,
  onStopLeftover,
  onNavigateChat,
  onViewVaultLog,
}: BackgroundTaskRowProps) {
  const t = useTranslations('backgroundTasks');
  const tErrorCategory = useTranslations('progressSteps.errorCategories');
  const locale = useLocale();
  const config = STATUS_CONFIG[task.status as keyof typeof STATUS_CONFIG] ?? STATUS_CONFIG.running;
  // `?? null` folds the optional `undefined` into `null` so `!== null` narrows.
  const progressPercent = task.progress_percent ?? null;
  const shellPid = task.pid ?? null;
  const exitCode = task.exit_code ?? null;
  const StatusIcon = config.icon;
  const hasLeftover = task.kind === 'shell' && task.status !== 'running' && (task.leftover_processes ?? 0) > 0;
  const canViewVaultLog = Boolean(task.vault_log_ref && task.chat_id && onViewVaultLog);
  const LogActionIcon = canViewVaultLog ? FileText : Navigation;
  const interactivePrompt =
    task.kind === 'shell' &&
    task.status === 'running' &&
    task.waiting_for_input === true &&
    Array.isArray(task.interactive_prompt?.options) &&
    task.interactive_prompt.options.length > 0
      ? task.interactive_prompt
      : null;

  const handleSecondaryAction = () => {
    if (onViewVaultLog && task.chat_id && task.vault_log_ref) {
      onViewVaultLog(task.chat_id, task.vault_log_ref);
      return;
    }
    if (task.chat_id) {
      onNavigateChat(task.chat_id);
    }
  };

  return (
    <div className="px-4 py-3 transition-colors hover:bg-muted/30">
      <div className="flex items-start gap-2.5">
        <StatusIcon className={cn('mt-0.5 h-4 w-4 shrink-0', config.className)} />
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 text-sm leading-snug text-foreground">{task.prompt}</p>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span className={cn('h-1.5 w-1.5 rounded-full', config.dotColor)} />
            <span>{t(task.status)}</span>
            <span className="text-border">·</span>
            <span>{formatRelativeTime(new Date(task.created_at * 1000).toISOString(), locale)}</span>
            {shellPid !== null && task.kind === 'shell' && (
              <>
                <span className="text-border">·</span>
                <span>{t('shellPid', { pid: shellPid })}</span>
              </>
            )}
            {exitCode !== null && task.status !== 'running' && (
              <>
                <span className="text-border">·</span>
                <span>{t('exitCode', { code: exitCode })}</span>
              </>
            )}
            {task.kind === 'shell' && task.status === 'running' && task.stdin_closed && (
              <>
                <span className="text-border">·</span>
                <span className="text-[10px] text-muted-foreground/80">{t('stdinClosed')}</span>
              </>
            )}
            {task.kind === 'shell' && task.status === 'running' && task.waiting_for_input && (
              <>
                <span className="text-border">·</span>
                <span
                  className="rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-300"
                  data-testid="background-task-waiting-for-input"
                >
                  {t('waitingForInput')}
                </span>
              </>
            )}
          </div>

          {task.error_category && (
            <p className="mt-1 text-xs text-destructive-text">
              {translateOrRaw(tErrorCategory, task.error_category, task.error_category)}
            </p>
          )}

          {progressPercent !== null && task.status === 'running' && (
            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-muted">
              <div
                className="h-full rounded-full bg-primary transition-all"
                style={{ width: `${Math.min(100, Math.max(0, progressPercent))}%` }}
              />
            </div>
          )}

          {task.status === 'orphaned' && <p className="mt-1 text-xs text-warning">{t('orphanedHint')}</p>}

          {task.status === 'blocked' && (
            <p className="mt-1 text-xs text-warning" data-testid="background-task-blocked-hint">
              {t('blockedHint')}
            </p>
          )}

          {hasLeftover && (
            <p className="mt-1 text-xs text-warning" data-testid="background-task-leftover-hint">
              {t('leftoverHint')}
            </p>
          )}

          {task.result_preview && (
            <p className="mt-1.5 line-clamp-2 rounded bg-muted/50 px-2 py-1 text-xs text-muted-foreground/80">
              {task.result_preview}
            </p>
          )}

          {interactivePrompt && (
            <div className="mt-2 rounded-xl border border-border/50 bg-muted/30 p-2">
              <p className="line-clamp-2 text-xs font-medium leading-snug text-foreground">
                {interactivePrompt.question}
              </p>
              <fieldset className="mt-1.5 flex min-w-0 flex-wrap gap-1.5" aria-label={interactivePrompt.question}>
                {interactivePrompt.options.map((option) => (
                  <Button
                    key={option.id}
                    variant="secondary"
                    size="sm"
                    className="h-8 px-2.5 text-xs"
                    data-testid={`background-task-prompt-option-${option.id}`}
                    onClick={() => onPromptOptionSelect(task.task_id, option)}
                    disabled={!allowShellInput}
                  >
                    {option.label}
                  </Button>
                ))}
              </fieldset>
            </div>
          )}

          {task.status === 'running' ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {task.chat_id && (
                <>
                  {canViewVaultLog ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 px-2 text-xs"
                      data-testid="background-task-view-vault-log"
                      onClick={handleSecondaryAction}
                    >
                      <LogActionIcon className="mr-1 h-3 w-3" />
                      {t('viewFullLog')}
                    </Button>
                  ) : (
                    <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={handleSecondaryAction}>
                      <LogActionIcon className="mr-1 h-3 w-3" />
                      {t('navigate')}
                    </Button>
                  )}
                </>
              )}
              <Button
                variant="ghost"
                size="sm"
                className="h-6 px-2 text-xs text-destructive-text hover:text-destructive-text"
                data-testid="background-task-cancel"
                onClick={() => onCancel(task.task_id)}
              >
                <IconStop className="mr-1 h-3 w-3" />
                {t('cancel')}
              </Button>
              {allowSteer && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-xs"
                  onClick={() => onToggleSteer(task.task_id)}
                >
                  <Navigation className="mr-1 h-3 w-3" />
                  {t('steer')}
                </Button>
              )}
              {allowShellInput && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-xs"
                  data-testid="background-task-shell-input-toggle"
                  onClick={() => onToggleShellInput(task.task_id)}
                >
                  <Terminal className="mr-1 h-3 w-3" />
                  {t('shellInput')}
                </Button>
              )}
            </div>
          ) : (
            (hasLeftover || task.chat_id) && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                {hasLeftover && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs text-red-600 hover:text-red-700 dark:text-red-400 dark:hover:text-red-300"
                    data-testid="background-task-leftover-stop"
                    onClick={() => onStopLeftover(task.task_id)}
                  >
                    <IconStop className="mr-1 h-3 w-3" />
                    {t('leftoverStop')}
                  </Button>
                )}
                {task.chat_id && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs"
                    data-testid={canViewVaultLog ? 'background-task-view-vault-log' : undefined}
                    onClick={handleSecondaryAction}
                  >
                    <LogActionIcon className="mr-1 h-3 w-3" />
                    {canViewVaultLog ? t('viewFullLog') : t('navigate')}
                  </Button>
                )}
              </div>
            )
          )}

          {allowSteer && steerTaskId === task.task_id && (
            <div className="mt-2 flex items-center gap-1.5">
              <Input
                className="h-7 text-xs"
                placeholder={t('steerPlaceholder')}
                value={steerInput}
                onChange={(e) => onSteerInputChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    onSteer(task.task_id);
                  }
                }}
              />
              <Button
                variant="default"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => onSteer(task.task_id)}
                disabled={!steerInput.trim()}
              >
                <Navigation className="h-3 w-3" />
              </Button>
            </div>
          )}

          {allowShellInput && shellInputTaskId === task.task_id && (
            <div className="mt-2 space-y-1.5">
              <Textarea
                className="min-h-[72px] resize-y text-xs font-mono"
                placeholder={t('shellInputPlaceholder')}
                value={shellInput}
                rows={3}
                data-testid="background-task-shell-input"
                onChange={(e) => onShellInputChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    onShellInputSend(task.task_id);
                  }
                }}
              />
              <p className="text-[10px] text-muted-foreground/80">{t('shellInputHint')}</p>
              <div className="flex flex-wrap items-center gap-1.5">
                <Button
                  variant="default"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  data-testid="background-task-shell-input-send"
                  onClick={() => onShellInputSend(task.task_id)}
                  disabled={!shellInput.trim()}
                >
                  <Terminal className="mr-1 h-3 w-3" />
                  {t('shellInput')}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  data-testid="background-task-shell-input-close"
                  onClick={() => onShellInputClose(task.task_id)}
                >
                  {t('shellInputClose')}
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
