'use client';

/**
 * [INPUT]
 * - store/useChatStore::messages, chatId, actionMode, agentConfig, selectedModels, compactionRefreshNonce, setActiveSessionAnalyticsId (POS: Chat state management store.)
 * - store/useConfigStore::showContextUsage (POS: User configuration store.)
 * - store/useProviderStore::defaultModelConfig (POS: Default base/fast model selection for detecting mid-chat model switches.)
 * - ./useContextHealthPanel::useContextHealthPanel (POS: Panel open state and strategy health of the chat in view.)
 * - ./ContextStrategyPanel, ./ContextBreakdown, ./TurnGrowthSparkline (POS: Panel and tooltip sections.)
 * - ./contextUsageFormat (POS: Pure display helpers.)
 * - lib/chat/contextPanelRequest::onContextPanelRequest (POS: Contract by which the `/context` command asks for the panel.)
 *
 * [OUTPUT]
 * - ContextUsageIndicator: token usage ring with strategy health dot, a token-breakdown tooltip and the strategy panel.
 *
 * [POS]
 * Context usage and memory strategy indicator for the chat window.
 * Displays the token usage ring and the strategy health status dot; hovering shows the token breakdown, clicking opens
 * the strategy panel (popover on desktop, bottom sheet on mobile). When the active model's context limit is unknown or
 * the user switches models mid-chat before the next turn responds, the indicator hides percentage arcs and stale
 * denominators rather than showing fabricated percentages. While the ring is on screen, the `/context` command opens
 * the same panel.
 */

import { useEffect, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/primitives/tooltip';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/primitives/popover';
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from '@/components/primitives/sheet';
import useChatStore from '@/store/useChatStore';
import useConfigStore from '@/store/useConfigStore';
import useProviderStore from '@/store/useProviderStore';
import type { ContextBudget } from '@/store/chat/types';
import { useShallow } from 'zustand/react/shallow';
import { useIsMobile } from '@/hooks/ui/useMediaQuery';
import { onContextPanelRequest } from '@/lib/chat/contextPanelRequest';
import { ContextBreakdown, hasContextBreakdown } from './ContextBreakdown';
import { ContextStrategyPanel } from './ContextStrategyPanel';
import TurnGrowthSparkline from './TurnGrowthSparkline';
import { useContextHealthPanel } from './useContextHealthPanel';
import { useContextWatermarkMetrics } from './useContextWatermarkMetrics';
import {
  STATUS_DOT_COLORS,
  budgetStatusToHealth,
  formatTokens,
  getTextColorByUsage,
  resolveDisplayStatus,
} from './contextUsageFormat';

function formatSelectionKey(selection?: { providerId: string; model: string } | null): string | null {
  if (!selection?.providerId || !selection.model) {
    return null;
  }
  return `${selection.providerId}/${selection.model}`;
}

function isSameModelName(activeModelKey: string, messageModelName: string): boolean {
  const activeNorm = activeModelKey.trim().toLowerCase();
  const msgNorm = messageModelName.trim().toLowerCase();
  if (!activeNorm || !msgNorm) {
    return true;
  }
  if (msgNorm === activeNorm) {
    return true;
  }
  const slashIdx = activeNorm.indexOf('/');
  const activeRaw = slashIdx >= 0 ? activeNorm.slice(slashIdx + 1) : activeNorm;
  if (!activeRaw) {
    return true;
  }
  return msgNorm === activeRaw || msgNorm.endsWith(`/${activeRaw}`) || activeNorm.endsWith(`/${msgNorm}`);
}

export default function ContextUsageIndicator() {
  const t = useTranslations('chat.contextUsage');
  const isMobile = useIsMobile();

  const showContextUsage = useConfigStore((state) => state.showContextUsage);
  const messages = useChatStore(useShallow((state) => state.messages));
  const chatId = useChatStore(useShallow((state) => state.chatId ?? null));
  const actionMode = useChatStore((state) => state.actionMode);
  const agentModelSelection = useChatStore((state) => state.agentConfig?.modelSelection ?? null);
  const selectedBaseModel = useChatStore((state) => state.selectedModels?.base ?? null);
  const compactionRefreshNonce = useChatStore((state) => state.compactionRefreshNonce);
  const setActiveSessionAnalyticsId = useChatStore((state) => state.setActiveSessionAnalyticsId);
  const defaultBaseModel = useProviderStore((state) => state.defaultModelConfig?.baseModel?.primary ?? null);
  const defaultFastModel = useProviderStore((state) => state.defaultModelConfig?.fastModeModel?.primary ?? null);
  const watermarkMetrics = useContextWatermarkMetrics(messages);
  const {
    panelOpen,
    setPanelOpen,
    health: contextHealth,
    loading: loadingHealth,
  } = useContextHealthPanel(chatId, compactionRefreshNonce);

  const activeModelKey = useMemo(() => {
    if (actionMode === 'fast') {
      return formatSelectionKey(defaultFastModel) ?? selectedBaseModel ?? formatSelectionKey(defaultBaseModel);
    }
    return (
      formatSelectionKey(agentModelSelection) ??
      selectedBaseModel ??
      formatSelectionKey(defaultBaseModel) ??
      null
    );
  }, [actionMode, agentModelSelection, defaultBaseModel, defaultFastModel, selectedBaseModel]);

  const latestBudgetMessage = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const msg = messages[i];
      if (msg.role === 'assistant' && msg.contextBudget) {
        return msg;
      }
    }
    return null;
  }, [messages]);
  const latestBudget = latestBudgetMessage?.contextBudget ?? null;

  // Remember which model was active when the current budget snapshot arrived so switching models
  // mid-chat clears the stale denominator immediately until the next turn replies.
  const [budgetModelAnchor, setBudgetModelAnchor] = useState<{
    chatId: string | null;
    budgetRef: ContextBudget | null;
    modelKey: string | null;
  }>({
    chatId,
    budgetRef: latestBudget,
    modelKey: activeModelKey,
  });

  if (budgetModelAnchor.chatId !== chatId || budgetModelAnchor.budgetRef !== latestBudget) {
    setBudgetModelAnchor({
      chatId,
      budgetRef: latestBudget,
      modelKey: activeModelKey,
    });
  } else if (budgetModelAnchor.modelKey === null && activeModelKey !== null) {
    setBudgetModelAnchor({
      chatId,
      budgetRef: latestBudget,
      modelKey: activeModelKey,
    });
  }

  // The ring shows only once a reply has used context and the setting is on; everything below reads this one gate.
  const contextBudget =
    showContextUsage && latestBudget !== null && latestBudget.current_tokens !== 0 ? latestBudget : null;
  const ringVisible = contextBudget !== null;

  // `/context` opens this panel; with no ring on screen nothing answers, and the command says so.
  useEffect(() => {
    if (!ringVisible) {
      return;
    }
    return onContextPanelRequest(() => setPanelOpen(true));
  }, [ringVisible, setPanelOpen]);

  const isModelSwitched = Boolean(
    contextBudget &&
      ((budgetModelAnchor.modelKey !== null &&
        activeModelKey !== null &&
        budgetModelAnchor.modelKey !== activeModelKey) ||
        (latestBudgetMessage?.modelName &&
          activeModelKey &&
          !isSameModelName(activeModelKey, latestBudgetMessage.modelName))),
  );
  const isUnknownWindow = contextBudget?.window_source === 'unknown';
  const hasUnknownDenominator = isUnknownWindow || isModelSwitched;

  const { percentage, displayUsage } = useMemo(() => {
    if (!contextBudget) {
      return { percentage: 0, displayUsage: '0 / 0' };
    }
    if (hasUnknownDenominator) {
      return { percentage: 0, displayUsage: formatTokens(contextBudget.current_tokens) };
    }
    const pct = Math.min(contextBudget.usage_percent, 100);
    const display = `${formatTokens(contextBudget.current_tokens)} / ${formatTokens(contextBudget.max_context_tokens)}`;
    return { percentage: pct, displayUsage: display };
  }, [contextBudget, hasUnknownDenominator]);

  const dotStatus = contextHealth
    ? resolveDisplayStatus(contextHealth)
    : hasUnknownDenominator
      ? 'inactive'
      : budgetStatusToHealth(contextBudget?.health_status);

  if (!contextBudget) {
    return null;
  }

  const strokeColor = percentage >= 90 ? '#ef4444' : percentage >= 75 ? '#f59e0b' : 'var(--primary-dark)';
  const textColor = hasUnknownDenominator ? 'text-muted-foreground' : getTextColorByUsage(percentage);

  const size = 16;
  const strokeWidth = 2.5;
  const radius = (size - strokeWidth) / 2;
  const circumference = 2 * Math.PI * radius;
  const strokeDashoffset = circumference - (percentage / 100) * circumference;

  let warningText = '';
  if (!hasUnknownDenominator) {
    if (percentage >= 90) {
      warningText = t('criticalWarning');
    } else if (percentage >= 75) {
      warningText = t('warning');
    }
  }

  const handleNavigateDetails = () => {
    setPanelOpen(false);
    if (chatId) {
      setActiveSessionAnalyticsId(chatId);
    }
  };

  const ringElement = (
    <output
      data-testid="context-usage-indicator"
      data-window-state={isModelSwitched ? 'switched' : isUnknownWindow ? 'unknown' : 'known'}
      className="relative inline-flex items-center justify-center cursor-pointer select-none p-1"
      aria-label={t('title')}
    >
      <svg width={size} height={size} className="rotate-[-90deg]" viewBox={`0 0 ${size} ${size}`}>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth={strokeWidth}
          className="text-muted-foreground/30"
        />
        {!hasUnknownDenominator && (
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke={strokeColor}
            strokeWidth={strokeWidth}
            strokeLinecap="round"
            strokeDasharray={circumference}
            strokeDashoffset={strokeDashoffset}
            style={{ transition: 'stroke-dashoffset 0.3s ease' }}
          />
        )}
      </svg>
      {dotStatus !== 'inactive' && (
        <span
          className={`absolute top-0.5 right-0.5 w-[5px] h-[5px] rounded-full ring-1 ring-background ${STATUS_DOT_COLORS[dotStatus]}`}
          aria-hidden="true"
        />
      )}
    </output>
  );

  const panelContent = (
    <ContextStrategyPanel
      health={contextHealth}
      loading={loadingHealth}
      chatId={chatId}
      usagePercent={percentage}
      contextBudget={contextBudget}
      watermarkMetrics={watermarkMetrics}
      windowUnknown={hasUnknownDenominator}
      onNavigateDetails={handleNavigateDetails}
    />
  );

  const tooltipSummaryText = isModelSwitched
    ? `${displayUsage} • ${t('windowPendingAfterSwitch')}`
    : isUnknownWindow
      ? `${displayUsage} • ${t('windowUnknown')}`
      : `${percentage.toFixed(1)}% • ${displayUsage}`;

  const tooltipContent = (
    <div className="flex flex-col gap-1.5 py-1">
      <div className="flex items-center justify-between gap-4">
        <span className="font-medium text-foreground">{t('title')}</span>
        <span className={`${textColor} font-medium tabular-nums`}>{tooltipSummaryText}</span>
      </div>
      {contextBudget && hasContextBreakdown(contextBudget) ? (
        <ContextBreakdown
          budget={contextBudget}
          hidePercentageZone={hasUnknownDenominator}
          className="pt-1 border-t border-border/40"
        />
      ) : null}
      {watermarkMetrics.historyTurnTokens.length > 0 ? (
        <TurnGrowthSparkline
          metrics={watermarkMetrics}
          width={200}
          height={32}
          showBadge={!hasUnknownDenominator}
          className="mt-1"
        />
      ) : null}
      {warningText && (
        <div className={`mt-1 pt-1.5 border-t border-border/50 text-[11px] leading-relaxed ${textColor}`}>
          {warningText}
        </div>
      )}
    </div>
  );

  if (isMobile) {
    return (
      <TooltipProvider delayDuration={200}>
        <Sheet open={panelOpen} onOpenChange={setPanelOpen}>
          <Tooltip>
            <TooltipTrigger asChild>
              <SheetTrigger asChild>{ringElement}</SheetTrigger>
            </TooltipTrigger>
            <TooltipContent side="top" className="!bg-white dark:!bg-gray-900 border shadow-lg text-xs max-w-xs">
              {tooltipContent}
            </TooltipContent>
          </Tooltip>
          {/* A phone is shorter than the panel; the sheet scrolls so the compress control below the fold stays reachable. */}
          <SheetContent side="bottom" className="max-h-[85vh] overflow-y-auto rounded-t-xl">
            <SheetHeader>
              <SheetTitle className="text-sm font-medium">{t('strategy.title')}</SheetTitle>
            </SheetHeader>
            {panelContent}
          </SheetContent>
        </Sheet>
      </TooltipProvider>
    );
  }

  return (
    <TooltipProvider delayDuration={200}>
      <Popover open={panelOpen} onOpenChange={setPanelOpen}>
        <Tooltip>
          <TooltipTrigger asChild>
            <PopoverTrigger asChild>{ringElement}</PopoverTrigger>
          </TooltipTrigger>
          <TooltipContent side="top" className="!bg-white dark:!bg-gray-900 border shadow-lg text-xs max-w-xs">
            {tooltipContent}
          </TooltipContent>
        </Tooltip>
        {/* Radix sizes the popover to its widest line, so `w-auto` would stretch the card to the longest hint.
            Its height is capped at the room above the ring, so a short window scrolls the panel instead of pushing its top out of reach. */}
        <PopoverContent
          side="top"
          align="center"
          className="w-80 p-0 border shadow-lg max-h-[var(--radix-popover-content-available-height)] overflow-y-auto"
          sideOffset={8}
        >
          {panelContent}
        </PopoverContent>
      </Popover>
    </TooltipProvider>
  );
}
