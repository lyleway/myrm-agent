'use client';

/**
 * [INPUT]
 * - ./useSessionTelemetry::useSessionTelemetry, formatTokens, formatUsd (POS: 统一会话遥测数据)
 * - ./TelemetryPopoverContent::TelemetryPopoverContent (POS: 总览 / 单价双页签内容)
 * - @/hooks/ui/useMediaQuery::useIsMobile (POS: 桌面 Popover / 手机 Sheet)
 *
 * [OUTPUT]
 * - ComposerTelemetryPill: 输入框底栏唯一遥测胶囊（零消耗时彻底隐藏）
 *
 * [POS]
 * 输入框底栏的统一遥测入口，点击在单层 Popover（桌面）或 Sheet（手机）内展开总览与模型单价。
 */

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Activity, ShieldAlert, Zap } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/primitives/popover';
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from '@/components/primitives/sheet';
import { useIsMobile } from '@/hooks/ui/useMediaQuery';
import { cn } from '@/lib/utils/classnameUtils';
import { TelemetryPopoverContent } from './TelemetryPopoverContent';
import { formatTokens, formatUsd, useSessionTelemetry } from './useSessionTelemetry';

export function ComposerTelemetryPill() {
  const t = useTranslations('chat.telemetry');
  const isMobile = useIsMobile();
  const [open, setOpen] = useState(false);
  const telemetry = useSessionTelemetry();

  if (!telemetry.visible) {
    return null;
  }

  const spendLabel = telemetry.sandbox
    ? telemetry.sessionWu > 0
      ? `${telemetry.sessionWu.toLocaleString()} WU`
      : null
    : telemetry.sessionCost > 0
      ? formatUsd(telemetry.sessionCost)
      : null;

  const pill = (
    <button
      type="button"
      data-testid="composer-telemetry-pill"
      aria-label={t('pillLabel')}
      title={t('pillLabel')}
      className={cn(
        'inline-flex h-6 shrink-0 items-center gap-1.5 rounded-full border px-2 text-[11px] font-mono tabular-nums cursor-pointer',
        'transition-colors duration-200 motion-reduce:transition-none',
        telemetry.ecoActive
          ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
          : telemetry.isCacheActive
            ? 'border-emerald-500/30 bg-background text-emerald-600 hover:bg-muted dark:text-emerald-400'
            : 'border-border/60 bg-background text-muted-foreground hover:bg-muted hover:text-foreground',
      )}
    >
      {telemetry.ecoActive ? (
        <ShieldAlert className="h-3 w-3 shrink-0" aria-hidden="true" />
      ) : (
        <Activity className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden="true" />
      )}
      {telemetry.hasUsage && <span>{formatTokens(telemetry.totalTokens)}</span>}
      {telemetry.isCacheActive && (
        <span className="hidden sm:inline-flex items-center gap-0.5 text-[10px] font-semibold">
          <Zap className="h-2.5 w-2.5 fill-current" aria-hidden="true" />
          {telemetry.hitRate.toFixed(0)}%
        </span>
      )}
      {spendLabel && <span className="hidden sm:inline text-muted-foreground">{spendLabel}</span>}
      {telemetry.hasBudgetAlert && telemetry.budgetStatus && (
        <span className="font-semibold">{telemetry.budgetStatus.usage_pct.toFixed(0)}%</span>
      )}
    </button>
  );

  const content = <TelemetryPopoverContent telemetry={telemetry} onClose={() => setOpen(false)} />;

  if (isMobile) {
    return (
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetTrigger asChild>{pill}</SheetTrigger>
        <SheetContent side="bottom" className="max-h-[85vh] overflow-y-auto rounded-t-xl">
          <SheetHeader>
            <SheetTitle className="text-sm font-medium">{t('pillLabel')}</SheetTitle>
          </SheetHeader>
          <div className="mt-3">{content}</div>
        </SheetContent>
      </Sheet>
    );
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{pill}</PopoverTrigger>
      <PopoverContent
        align="end"
        side="top"
        sideOffset={8}
        className="w-96 max-h-[var(--radix-popover-content-available-height)] overflow-y-auto rounded-xl border border-border bg-popover p-3.5 shadow-xl"
      >
        {content}
      </PopoverContent>
    </Popover>
  );
}
