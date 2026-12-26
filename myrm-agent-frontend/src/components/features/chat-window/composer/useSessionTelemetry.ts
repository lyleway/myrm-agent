'use client';

/**
 * [INPUT]
 * - @/store/useChatStore (POS: 当前会话消息、模型与会话 id)
 * - @/hooks/billing/{useEntitlements,useBillingCatalog} (POS: Sandbox WU 余额与换算率)
 * - @/services/budget::getBudgetStatus (POS: 会话/当日预算与 eco 模式状态)
 * - @/lib/deploy-mode::{isSandbox,isLocalMode} (POS: 部署模式判定)
 *
 * [OUTPUT]
 * - useSessionTelemetry: 单次 O(N) 聚合当前会话 Token / Prompt Cache / WU / USD / 预算的统一遥测 Hook
 * - formatTokens / formatUsd: 统一数值格式化纯函数
 *
 * [POS]
 * 为遥测胶囊与浮层提供单一数据源，避免多组件重复遍历消息列表。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useBillingCatalog } from '@/hooks/billing/useBillingCatalog';
import { useEntitlements } from '@/hooks/billing/useEntitlements';
import { isLocalMode, isSandbox } from '@/lib/deploy-mode';
import { getBudgetStatus, type BudgetStatus } from '@/services/budget';
import useChatStore from '@/store/useChatStore';

const WU_PER_USD_FALLBACK = 1000;
const MIN_TURNS_FOR_ETA = 3;
const ESTIMATED_TURNS_PER_DAY = 30;
const ECO_ACTIVE_STATUSES = new Set(['warning', 'finalization', 'exceeded']);

export function formatTokens(tokens: number): string {
  if (tokens >= 1_000_000) {
    return `${(tokens / 1_000_000).toFixed(1)}M`;
  }
  if (tokens >= 1_000) {
    return `${(tokens / 1_000).toFixed(1)}K`;
  }
  return `${tokens}`;
}

export function formatUsd(usd: number): string {
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(3)}`;
}

const finiteAmount = (value: number | undefined): number => (typeof value === 'number' ? value : 0);

export interface SessionTelemetry {
  sandbox: boolean;
  local: boolean;
  chatId: string | null;
  currentModel: string;
  totalTokens: number;
  totalCachedTokens: number;
  totalNetSavingsUsd: number;
  hitRate: number;
  isCacheActive: boolean;
  lastTurnWu: number;
  sessionWu: number;
  lastTurnCost: number;
  sessionCost: number;
  assistantTurns: number;
  balanceWu: number | null;
  rolloverWu: number;
  topupWu: number;
  baseAllowanceWu: number;
  etaDays: number | null;
  budgetStatus: BudgetStatus | null;
  ecoActive: boolean;
  hasUsage: boolean;
  hasSpend: boolean;
  hasBudgetAlert: boolean;
  visible: boolean;
}

export function useSessionTelemetry(): SessionTelemetry {
  const sandbox = isSandbox();
  const local = isLocalMode();
  const messages = useChatStore((s) => s.messages);
  const chatId = useChatStore((s) => s.chatId ?? null);
  const baseModel = useChatStore((s) => s.selectedModels.base);
  const { entitlements } = useEntitlements();
  const { catalog } = useBillingCatalog();
  const [budgetStatus, setBudgetStatus] = useState<BudgetStatus | null>(null);
  const latestRead = useRef(0);

  const refreshBudget = useCallback(async () => {
    const read = ++latestRead.current;
    let next: BudgetStatus | null = null;
    try {
      next = await getBudgetStatus();
    } catch {
      next = null;
    }
    if (read === latestRead.current) {
      setBudgetStatus(next);
    }
  }, []);

  useEffect(() => {
    void refreshBudget();
    const handler = () => {
      void refreshBudget();
    };
    window.addEventListener('budget_updated', handler);
    window.addEventListener('budget_alert', handler);
    return () => {
      window.removeEventListener('budget_updated', handler);
      window.removeEventListener('budget_alert', handler);
    };
  }, [refreshBudget]);

  const wuPerUsd = catalog?.topup_wu_per_usd ?? WU_PER_USD_FALLBACK;

  // Single O(N) pass over messages for both token/cache economics and session WU/USD spend.
  const aggregates = useMemo(() => {
    let totalTokens = 0;
    let totalPromptTokens = 0;
    let totalCachedTokens = 0;
    let totalNetSavingsUsd = 0;
    let hasEffectiveCache = false;
    let sessionWu = 0;
    let sessionCost = 0;
    let lastTurnWu = 0;
    let lastTurnCost = 0;
    let assistantTurns = 0;

    for (const msg of messages) {
      if (msg.usage) {
        totalTokens += finiteAmount(msg.usage.total_tokens);
        totalPromptTokens += finiteAmount(msg.usage.prompt_tokens);
        totalCachedTokens += finiteAmount(msg.usage.cached_tokens);
        totalNetSavingsUsd += finiteAmount(msg.usage.net_savings_usd);
        hasEffectiveCache ||= msg.usage.has_effective_cache === true;
      }

      if (msg.role === 'assistant') {
        const wu = msg.wuConsumed ?? (msg.costUsd ? Math.max(1, Math.round(msg.costUsd * wuPerUsd)) : 0);
        const cost = msg.costUsd ?? 0;
        if (wu > 0 || cost > 0) {
          sessionWu += wu;
          sessionCost += cost;
          lastTurnWu = wu;
          lastTurnCost = cost;
          assistantTurns += 1;
        }
      }
    }

    const hitRate = totalPromptTokens > 0 ? (totalCachedTokens / totalPromptTokens) * 100 : 0;
    const isCacheActive = hasEffectiveCache || (totalCachedTokens >= 1024 && totalNetSavingsUsd >= 0.0001);

    return {
      totalTokens,
      totalCachedTokens,
      totalNetSavingsUsd,
      hitRate,
      isCacheActive,
      sessionWu,
      sessionCost,
      lastTurnWu,
      lastTurnCost,
      assistantTurns,
    };
  }, [messages, wuPerUsd]);

  const balanceWu = sandbox && entitlements ? entitlements.balance_wu : null;
  const rolloverWu =
    sandbox && entitlements ? Math.max(0, entitlements.subscription_wu - entitlements.monthly_allowance_wu) : 0;
  const baseAllowanceWu =
    sandbox && entitlements ? Math.min(entitlements.subscription_wu, entitlements.monthly_allowance_wu) : 0;
  const topupWu = sandbox && entitlements ? entitlements.topup_wu : 0;

  let etaDays: number | null = null;
  if (balanceWu && aggregates.assistantTurns >= MIN_TURNS_FOR_ETA && aggregates.sessionWu > 0) {
    const dailyBurn = (aggregates.sessionWu / aggregates.assistantTurns) * ESTIMATED_TURNS_PER_DAY;
    etaDays = dailyBurn > 0 ? Math.round(balanceWu / dailyBurn) : null;
  }

  const budgetEnabled = Boolean(budgetStatus && budgetStatus.enabled && budgetStatus.status !== 'disabled');
  const ecoActive = Boolean(budgetEnabled && budgetStatus && ECO_ACTIVE_STATUSES.has(budgetStatus.status));
  const hasUsage = aggregates.totalTokens > 0;
  const hasSpend = (sandbox && aggregates.sessionWu > 0) || (local && aggregates.sessionCost > 0);
  const hasBudgetAlert = Boolean(budgetEnabled && budgetStatus && budgetStatus.status !== 'ok');

  return {
    sandbox,
    local,
    chatId,
    currentModel: baseModel || 'default',
    ...aggregates,
    balanceWu,
    rolloverWu,
    topupWu,
    baseAllowanceWu,
    etaDays,
    budgetStatus: budgetEnabled ? budgetStatus : null,
    ecoActive,
    hasUsage,
    hasSpend,
    hasBudgetAlert,
    visible: hasUsage || hasSpend || hasBudgetAlert,
  };
}
