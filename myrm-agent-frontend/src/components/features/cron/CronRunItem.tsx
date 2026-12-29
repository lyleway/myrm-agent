'use client';

import { memo, useState } from 'react';
import { useTranslations, useLocale } from 'next-intl';
import { ChevronDown, ChevronUp, Cpu, Send, CircleX, Coins, ShieldAlert, ShieldCheck, Zap, ShieldAlert as ShieldWarning } from 'lucide-react';

import { cn } from '@/lib/utils/classnameUtils';
import type { CronRun } from '@/services/cron';
import CronRunBlockedActions from './CronRunBlockedActions';
import CronRunSteps from './CronRunSteps';
import {
  connectorCategoryLabelKey,
  formatDuration,
  formatTime,
  runStatusLabelKey,
  skipReasonLabelKey,
  triggerSourceLabelKey,
} from './cron-utils';
import { useJobDisplayName } from './useJobDisplayName';

interface CronRunItemProps {
  run: CronRun;
  isLast: boolean;
  showJobName?: boolean;
}

function formatTokens(n: number): string {
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

const CronRunItem = memo<CronRunItemProps>(({ run, isLast, showJobName }) => {
  const t = useTranslations('cron');
  const locale = useLocale();
  const jobDisplayName = useJobDisplayName();
  const [expanded, setExpanded] = useState(false);
  const isOk = run.status === 'ok';
  const isSkipped = run.status === 'skipped';
  const isCircuitBreak = run.status === 'circuit_break';
  const blockedCount = run.metadata?.blockedCount ?? 0;
  const hasContent = !!(run.output || run.error) || blockedCount > 0;
  const skipLabelKey = isSkipped ? skipReasonLabelKey(run.output) : undefined;
  const displayOutput = skipLabelKey ? t(skipLabelKey) : run.output;
  const sourceLabelKey = run.trigger_source ? triggerSourceLabelKey(run.trigger_source) : undefined;
  const verification = run.metadata?.verification;
  const monitorContractError = run.metadata?.monitor_contract_error;
  const monitorContractErrorLabel =
    monitorContractError === 'invalid_json_like_output'
      ? t('monitorContractErrorInvalidJson')
      : monitorContractError
        ? t('monitorContractErrorGeneric')
        : null;
  const monitorFailureCount =
    typeof run.metadata?.monitor_failure_count === 'number' &&
    Number.isInteger(run.metadata.monitor_failure_count) &&
    run.metadata.monitor_failure_count > 0
      ? run.metadata.monitor_failure_count
      : null;
  const monitorFailureCountLabel = monitorFailureCount
    ? t('monitorContractErrorCount', { count: monitorFailureCount })
    : null;
  const verificationLabel =
    verification?.status === 'pass'
      ? t('verificationPass')
      : verification?.status === 'fail'
        ? t('verificationFail')
        : verification?.status === 'skipped'
          ? t('verificationSkipped')
          : verification?.status === 'error'
            ? t('verificationError')
            : null;

  const deliveryLabel =
    run.delivery_status === 'delivered'
      ? t('deliveryDelivered')
      : run.delivery_status === 'failed'
        ? t('deliveryFailed')
        : run.delivery_status === 'skipped'
          ? t('deliverySkipped')
          : null;

  const deliveryIcon =
    run.delivery_status === 'delivered' ? (
      <Send className="h-3 w-3 text-green-500" />
    ) : run.delivery_status === 'failed' ? (
      <CircleX className="h-3 w-3 text-destructive-text" />
    ) : null;

  return (
    <div className="flex gap-3">
      <div className="flex flex-col items-center shrink-0 w-4">
        <div
          className={cn(
            'h-3 w-3 rounded-full border-2 shrink-0',
            isOk
              ? 'border-green-500 bg-green-500/20'
              : isSkipped
                ? 'border-amber-500 bg-amber-500/20'
                : isCircuitBreak
                  ? 'border-rose-500 bg-rose-500/20'
                  : 'border-destructive bg-destructive/20',
          )}
        />
        {!isLast && <div className="flex-1 w-px bg-border mt-1" />}
      </div>

      <div className={cn('flex-1 min-w-0 pb-4', isLast && 'pb-0')}>
        <div className="flex items-center gap-1.5 flex-wrap">
          <span
            className={cn(
              'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium leading-tight',
              isOk
                ? 'bg-green-500/10 text-green-600 dark:text-green-400 border-green-500/20'
                : isSkipped
                  ? 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20'
                  : isCircuitBreak
                    ? 'bg-rose-500/10 text-rose-600 dark:text-rose-400 border-rose-500/20'
                    : 'bg-destructive/10 text-destructive-text border-destructive/20',
            )}
          >
            <span
              className={cn(
                'h-1.5 w-1.5 rounded-full',
                isOk
                  ? 'bg-green-500'
                  : isSkipped
                    ? 'bg-amber-500'
                    : isCircuitBreak
                      ? 'bg-rose-500 animate-pulse'
                      : 'bg-destructive',
              )}
            />
            {t(runStatusLabelKey(run.status))}
          </span>

          {showJobName && run.job_name && (
            <span className="text-xs font-medium text-foreground truncate max-w-[120px]">
              {jobDisplayName(run.job_name)}
            </span>
          )}

          {run.trigger_source && run.trigger_source !== 'cron' && (
            <span className="inline-flex items-center gap-0.5 text-[10px] text-cyan-600 dark:text-cyan-400 bg-cyan-500/10 rounded px-1 py-0.5">
              <Zap className="h-2.5 w-2.5" />
              {sourceLabelKey ? t(sourceLabelKey) : run.trigger_source}
            </span>
          )}

          {run.model && (
            <span className="inline-flex items-center gap-0.5 text-[10px] text-muted-foreground bg-muted rounded px-1 py-0.5">
              <Cpu className="h-2.5 w-2.5" />
              {run.model.split('/').pop()}
            </span>
          )}

          {deliveryIcon && (
            <span
              className="inline-flex items-center gap-0.5"
              title={run.delivery_error ?? deliveryLabel ?? run.delivery_status}
            >
              {deliveryIcon}
              {run.delivery_status === 'failed' && (
                <span className="text-[10px] text-destructive-text">{deliveryLabel}</span>
              )}
            </span>
          )}

          {blockedCount > 0 && (
            <span
              className="inline-flex items-center gap-0.5 text-[10px] text-warning"
              title={t('blockedTitle', { count: blockedCount })}
            >
              <ShieldWarning aria-hidden="true" className="h-3 w-3" />
              {t('blockedBadge', { count: blockedCount })}
            </span>
          )}

          {monitorContractErrorLabel && (
            <span
              className="inline-flex items-center gap-0.5 text-[10px] text-amber-600 dark:text-amber-400"
              title={monitorContractErrorLabel}
            >
              <ShieldAlert className="h-3 w-3" />
              {t('monitorContractError')}
            </span>
          )}

          {verificationLabel && (
            <span
              className={cn(
                'inline-flex items-center gap-0.5 text-[10px] rounded px-1 py-0.5',
                verification?.status === 'pass'
                  ? 'text-green-600 dark:text-green-400 bg-green-500/10'
                  : verification?.status === 'fail'
                    ? 'text-destructive-text bg-destructive/10'
                    : 'text-muted-foreground bg-muted',
              )}
              title={verification?.summary ?? verificationLabel}
            >
              <ShieldCheck className="h-3 w-3" />
              {verificationLabel}
            </span>
          )}

          <span className="text-xs text-muted-foreground">{formatDuration(run.duration_ms)}</span>
          <span className="text-xs text-muted-foreground">{formatTime(run.started_at, locale)}</span>

          {run.usage_total_tokens != null && run.usage_total_tokens > 0 && (
            <span className="inline-flex items-center gap-0.5 text-[10px] text-muted-foreground">
              <Coins className="h-2.5 w-2.5" />
              {formatTokens(run.usage_total_tokens)}
            </span>
          )}

          {hasContent && (
            <button
              onClick={() => setExpanded(!expanded)}
              className="text-xs text-muted-foreground hover:text-foreground transition-colors flex items-center gap-0.5 ml-auto"
            >
              {expanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
              {!expanded && t('viewOutput')}
            </button>
          )}
        </div>

        {!expanded && run.output && (
          <p className="text-xs text-muted-foreground mt-1 line-clamp-1 font-mono">{displayOutput}</p>
        )}
        {!expanded && verification?.status === 'fail' && isOk && (
          <p className="text-[11px] text-amber-600 dark:text-amber-400 mt-1">{t('verificationRunOkReviewFailed')}</p>
        )}
        {!expanded && monitorContractErrorLabel && (
          <p className="text-[11px] text-amber-600 dark:text-amber-400 mt-1">{monitorContractErrorLabel}</p>
        )}
        {!expanded && monitorFailureCountLabel && (
          <p className="text-[11px] text-amber-600 dark:text-amber-400 mt-1">{monitorFailureCountLabel}</p>
        )}
        {!expanded && isCircuitBreak && (
          <p className="text-[11px] text-rose-600 dark:text-rose-400 mt-1 font-medium">{t('circuitBreakBanner')}</p>
        )}
        {!expanded && !run.output && run.error && !isCircuitBreak && (
          <p className="text-xs text-destructive-text mt-1 line-clamp-1">{run.error}</p>
        )}

        {expanded && (
          <div className="mt-2 space-y-1.5">
            {isCircuitBreak && (
              <div className="bg-rose-500/10 border border-rose-500/20 rounded-lg p-2.5 text-xs text-rose-600 dark:text-rose-400 space-y-1">
                <div className="font-semibold flex items-center gap-1.5">
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
                  <span>{t('circuitBreakTitle')}</span>
                </div>
                <p className="text-[11px] opacity-90 leading-relaxed">{t('circuitBreakDesc')}</p>
              </div>
            )}
            {run.usage_input_tokens != null && (
              <div className="flex gap-3 text-[10px] text-muted-foreground">
                <span>
                  {t('statInput')}: {formatTokens(run.usage_input_tokens)}
                </span>
                {run.usage_output_tokens != null && (
                  <span>
                    {t('statOutput')}: {formatTokens(run.usage_output_tokens)}
                  </span>
                )}
              </div>
            )}
            <CronRunSteps run={run} />
            {run.output && (
              <pre className="text-xs text-muted-foreground bg-muted/50 rounded-lg p-2 overflow-x-auto whitespace-pre-wrap break-words font-mono max-h-60 overflow-y-auto">
                {displayOutput}
              </pre>
            )}
            {run.error && !isCircuitBreak && (
              <pre className="text-xs text-destructive-text bg-destructive/5 rounded-lg p-2 overflow-x-auto whitespace-pre-wrap break-words max-h-40 overflow-y-auto">
                {run.error}
              </pre>
            )}
            {run.delivery_error && (
              <div className="space-y-1">
                <p className="text-[10px] text-destructive-text break-words">
                  {t('deliveryError')}: {run.delivery_error}
                </p>
                {run.metadata?.connector_failure && (
                  <div className="flex items-start gap-1.5 rounded-lg border border-destructive/30 bg-destructive/5 px-2.5 py-1.5">
                    <ShieldAlert className="h-3.5 w-3.5 text-destructive-text shrink-0 mt-0.5" />
                    <div className="space-y-0.5 text-[11px]">
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium text-destructive-text">{t('connectorDegradedBadge')}</span>
                        <span className="text-[10px] text-muted-foreground bg-background/50 px-1 py-0.5 rounded">
                          {t(connectorCategoryLabelKey(run.metadata.connector_failure.category))}
                        </span>
                      </div>
                      {run.metadata.connector_failure.target && (
                        <p className="text-muted-foreground font-mono text-[10px] truncate">
                          {run.metadata.connector_failure.target}
                        </p>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}
            {blockedCount > 0 && (
              <CronRunBlockedActions count={blockedCount} actions={run.metadata?.blockedActions ?? []} />
            )}
            {monitorContractErrorLabel && (
              <div className="flex items-start gap-1.5 rounded-lg border border-amber-500/30 bg-amber-500/5 px-2.5 py-1.5">
                <ShieldAlert className="h-3.5 w-3.5 text-amber-500 shrink-0 mt-0.5" />
                <div className="space-y-0.5">
                  <p className="text-[11px] font-medium text-amber-700 dark:text-amber-300">
                    {t('monitorContractError')}
                  </p>
                  <p className="text-[11px] text-amber-700 dark:text-amber-300">{monitorContractErrorLabel}</p>
                  {monitorFailureCountLabel && (
                    <p className="text-[11px] text-amber-700 dark:text-amber-300">{monitorFailureCountLabel}</p>
                  )}
                </div>
              </div>
            )}
            {verification && (
              <div
                className={cn(
                  'rounded-lg border px-2.5 py-2 space-y-1',
                  verification.status === 'pass'
                    ? 'border-green-500/30 bg-green-500/5'
                    : verification.status === 'fail'
                      ? 'border-destructive/30 bg-destructive/5'
                      : 'border-border/40 bg-muted/30',
                )}
              >
                <p className="text-[11px] font-medium text-foreground">{t('verificationSummary')}</p>
                <p className="text-[11px] text-muted-foreground">{verificationLabel}</p>
                {verification.summary && (
                  <p className="text-[11px] text-muted-foreground whitespace-pre-wrap break-words">
                    {verification.summary}
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
});

CronRunItem.displayName = 'CronRunItem';
export default CronRunItem;
