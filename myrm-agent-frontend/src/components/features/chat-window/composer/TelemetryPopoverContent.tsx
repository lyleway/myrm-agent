'use client';

/**
 * [INPUT]
 * - ./useSessionTelemetry::SessionTelemetry, formatTokens, formatUsd (POS: 单次聚合的会话遥测快照)
 * - ./ModelPricingSection::ModelPricingSection (POS: 同浮层内联的模型单价矩阵页签)
 * - @/store/useChatStore::setActiveSessionAnalyticsId (POS: 打开会话分析抽屉)
 *
 * [OUTPUT]
 * - TelemetryPopoverContent: 统一遥测浮层内容（总览 / 单价双页签，零嵌套浮层）
 *
 * [POS]
 * 供 ComposerTelemetryPill 在桌面 Popover 或手机 Sheet 内渲染。
 */

import { useState } from 'react';
import Link from '@/lib/router-link';
import { useTranslations } from 'use-intl';
import { BarChart3, Shield, Zap } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import useChatStore from '@/store/useChatStore';
import { ModelPricingSection } from './ModelPricingSection';
import { formatTokens, formatUsd, type SessionTelemetry } from './useSessionTelemetry';

type TelemetryTab = 'overview' | 'pricing';

interface TelemetryPopoverContentProps {
  telemetry: SessionTelemetry;
  onClose: () => void;
}

export function TelemetryPopoverContent({ telemetry, onClose }: TelemetryPopoverContentProps) {
  const tTel = useTranslations('chat.telemetry');
  const tCost = useTranslations('chat.costHud');
  const tBilling = useTranslations('billing');
  const tSpend = useTranslations('billing.spendSurface');
  const tNotif = useTranslations('notifications');
  const [tab, setTab] = useState<TelemetryTab>('overview');

  const openAnalytics = () => {
    if (telemetry.chatId) {
      useChatStore.getState().setActiveSessionAnalyticsId(telemetry.chatId);
    }
    onClose();
  };

  return (
    <div className="space-y-3 text-xs">
      <div className="inline-flex w-full rounded-lg border border-border/50 bg-muted/60 p-0.5">
        <button
          type="button"
          aria-pressed={tab === 'overview'}
          onClick={() => setTab('overview')}
          className={cn(
            'flex-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors motion-reduce:transition-none cursor-pointer',
            tab === 'overview' ? 'bg-background text-foreground shadow-2xs' : 'text-muted-foreground hover:text-foreground',
          )}
        >
          {tTel('overviewTab')}
        </button>
        <button
          type="button"
          aria-pressed={tab === 'pricing'}
          onClick={() => setTab('pricing')}
          className={cn(
            'flex-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors motion-reduce:transition-none cursor-pointer',
            tab === 'pricing' ? 'bg-background text-foreground shadow-2xs' : 'text-muted-foreground hover:text-foreground',
          )}
        >
          {tTel('pricingTab')}
        </button>
      </div>

      {tab === 'pricing' ? (
        <ModelPricingSection currentModel={telemetry.currentModel} active={tab === 'pricing'} />
      ) : (
        <div className="space-y-2.5">
          <div className="rounded-lg border border-border/60 bg-muted/30 p-2.5 space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">{tTel('tokens')}</span>
              <span className="font-mono font-semibold tabular-nums text-foreground">
                {formatTokens(telemetry.totalTokens)}
              </span>
            </div>
            {(telemetry.isCacheActive || telemetry.totalCachedTokens > 0) && (
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-muted-foreground">
                  <Zap className={cn('h-3 w-3', telemetry.isCacheActive && 'text-emerald-500 fill-current')} />
                  {tTel('cacheHit')}
                </span>
                <span
                  className={cn(
                    'font-mono font-medium tabular-nums',
                    telemetry.isCacheActive ? 'text-emerald-600 dark:text-emerald-400' : 'text-foreground',
                  )}
                >
                  {telemetry.hitRate.toFixed(0)}%
                  {telemetry.totalNetSavingsUsd > 0 && (
                    <span className="ml-1.5 opacity-90">
                      {tCost('savedAmount', { amount: formatUsd(telemetry.totalNetSavingsUsd) })}
                    </span>
                  )}
                </span>
              </div>
            )}
          </div>

          {telemetry.hasSpend && (
            <div className="rounded-lg border border-border/60 bg-muted/30 p-2.5 space-y-1.5">
              <div className="text-[11px] font-medium text-foreground">{tTel('sessionSpend')}</div>
              {telemetry.sandbox ? (
                <>
                  <div className="flex items-center justify-between tabular-nums">
                    <span className="text-muted-foreground">{tSpend('turnWu', { wu: telemetry.lastTurnWu })}</span>
                    <span className="font-medium text-foreground">
                      {tSpend('sessionWu', { wu: telemetry.sessionWu.toLocaleString() })}
                    </span>
                  </div>
                  {telemetry.balanceWu !== null && (
                    <div className="space-y-1 border-t border-border/40 pt-1.5">
                      <div className="flex items-center justify-between tabular-nums">
                        <span className="text-muted-foreground">{tBilling('wuBalance')}</span>
                        <span className="font-medium text-foreground">
                          {telemetry.balanceWu.toLocaleString()} WU
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[11px] tabular-nums text-muted-foreground">
                        <span>{tBilling('baseAllowance')}</span>
                        <span>{telemetry.baseAllowanceWu.toLocaleString()}</span>
                      </div>
                      {telemetry.rolloverWu > 0 && (
                        <div className="flex items-center justify-between text-[11px] tabular-nums text-emerald-600 dark:text-emerald-400">
                          <span>{tTel('rollover')}</span>
                          <span>+{telemetry.rolloverWu.toLocaleString()}</span>
                        </div>
                      )}
                      {telemetry.topupWu > 0 && (
                        <div className="flex items-center justify-between text-[11px] tabular-nums text-primary">
                          <span>{tTel('topup')}</span>
                          <span>+{telemetry.topupWu.toLocaleString()}</span>
                        </div>
                      )}
                      {telemetry.etaDays !== null && telemetry.etaDays < 999 && (
                        <div className="text-[11px] text-muted-foreground">
                          {tSpend('burnEta', { days: telemetry.etaDays })}
                        </div>
                      )}
                    </div>
                  )}
                  <Link
                    href="/subscription"
                    onClick={onClose}
                    className="inline-block text-[11px] font-medium text-primary hover:underline"
                  >
                    {tTel('managePlan')}
                  </Link>
                </>
              ) : (
                <div className="flex items-center justify-between tabular-nums">
                  <span className="text-muted-foreground">
                    {tSpend('turnCost', { cost: telemetry.lastTurnCost.toFixed(4) })}
                  </span>
                  <span className="font-medium text-foreground">
                    {tSpend('sessionCost', { cost: telemetry.sessionCost.toFixed(4) })}
                  </span>
                </div>
              )}
            </div>
          )}

          {telemetry.budgetStatus && (
            <div className="rounded-lg border border-border/60 bg-muted/30 p-2.5 space-y-1">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 font-medium text-foreground">
                  {telemetry.ecoActive && <Shield className="h-3.5 w-3.5 text-emerald-500" />}
                  {tTel('budget')}
                </span>
                <span
                  className={cn(
                    'font-mono font-semibold tabular-nums',
                    telemetry.budgetStatus.status === 'exceeded'
                      ? 'text-destructive-text'
                      : telemetry.ecoActive
                        ? 'text-amber-600 dark:text-amber-400'
                        : 'text-foreground',
                  )}
                >
                  {telemetry.budgetStatus.usage_pct.toFixed(0)}%
                </span>
              </div>
              <p className="whitespace-pre-line text-[11px] text-muted-foreground">
                {tNotif('budgetCostSummary', {
                  session: telemetry.budgetStatus.session_cost_usd.toFixed(4),
                  today: telemetry.budgetStatus.today_cost_usd.toFixed(4),
                })}
              </p>
              {telemetry.ecoActive && (
                <p className="text-[11px] text-emerald-600 dark:text-emerald-400">{tNotif('ecoModeActive')}</p>
              )}
            </div>
          )}

          {telemetry.chatId && (
            <button
              type="button"
              onClick={openAnalytics}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-border/60 bg-card px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted transition-colors motion-reduce:transition-none cursor-pointer"
            >
              <BarChart3 className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{tTel('openAnalytics')}</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}
