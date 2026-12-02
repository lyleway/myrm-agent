import { useCallback, useEffect, useMemo, useState } from 'react';
import { useLocale, useTranslations } from 'next-intl';

import { toast } from '@/hooks/shared/useToast';
import { getApiUrl } from '@/lib/api';
import { runCuratorSweep } from '@/services/skill';
import type { BuiltinToolId } from '@/store/chat/types';
import type { Skill } from '@/store/skill/types';
import type { AgentSkillConfigMap } from '@/types/agentSkillConfig';

import type { ToolCost, Turn1CatalogPreview } from './ToolContextCostMeter';

/** 用户停手这么久才向服务端估算：连续勾选只估算最后一次。 */
const ESTIMATE_DEBOUNCE_MS = 500;

/** 服务端还没回答时的初值：没有任何可计量的工具。 */
const NO_COST: { toolCosts: ToolCost[]; mcpServerCount: number } = { toolCosts: [], mcpServerCount: 0 };

interface CostResponse {
  data?: {
    tool_costs?: unknown;
    mcp_server_count?: unknown;
    catalog_preview?: unknown;
  };
}

interface ToolContextCostOptions {
  /** 当前卡片不展示估算时不向服务端请求。 */
  estimate: boolean;
  enabledSkills: Skill[];
  skillIds: string[];
  skillConfigs: AgentSkillConfigMap;
  mcpNames: string[];
  builtinTools: BuiltinToolId[];
  onRefreshSkills?: () => Promise<void>;
}

function isToolCost(value: unknown): value is ToolCost {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const cost = value as Record<string, unknown>;
  return typeof cost.id === 'string' && typeof cost.tokens === 'number';
}

/** 服务端的目录预览缺任何一项都不展示，避免面板渲染半截数据。 */
function isCatalogPreview(value: unknown): value is Turn1CatalogPreview {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const preview = value as Record<string, unknown>;
  return (
    typeof preview.inline_count === 'number' &&
    typeof preview.hidden_count === 'number' &&
    typeof preview.overflow_count === 'number' &&
    typeof preview.catalog_tokens === 'number' &&
    typeof preview.search_mounted === 'boolean'
  );
}

/**
 * 工具上下文占用：向服务端询问草稿的内置工具与技能目录每轮占多少 token，并清理已过期的核心技能。
 *
 * 估算以请求体为标识：草稿内容不变就不重新请求，较早发出的请求在草稿变化后被中止，它的迟到应答不会覆盖新结果。
 * 工具描述随界面语言而异，所以语言也是请求体的一部分。
 */
export function useToolContextCost({
  estimate,
  enabledSkills,
  skillIds,
  skillConfigs,
  mcpNames,
  builtinTools,
  onRefreshSkills,
}: ToolContextCostOptions) {
  const tPanel = useTranslations('agent.configPanel');
  const locale = useLocale();
  const [cost, setCost] = useState(NO_COST);
  const [catalogPreview, setCatalogPreview] = useState<Turn1CatalogPreview | null>(null);
  const [answeredBody, setAnsweredBody] = useState<string | null>(null);
  const [isSmartPruning, setIsSmartPruning] = useState(false);

  const requestBody = useMemo(
    () =>
      JSON.stringify({
        skill_ids: skillIds,
        skill_configs: skillConfigs,
        mcp_servers: mcpNames,
        enabled_builtin_tools: builtinTools,
        locale,
      }),
    [skillIds, skillConfigs, mcpNames, builtinTools, locale],
  );

  useEffect(() => {
    if (!estimate) {
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const response = await fetch(getApiUrl('/user-agents/evaluate-action-space'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: requestBody,
          signal: controller.signal,
        });
        if (!response.ok) {
          return;
        }
        const resData: CostResponse = await response.json();
        if (controller.signal.aborted || !resData.data) {
          return;
        }
        const { tool_costs: toolCosts, mcp_server_count: mcpServerCount, catalog_preview: preview } = resData.data;
        if (Array.isArray(toolCosts) && toolCosts.every(isToolCost) && typeof mcpServerCount === 'number') {
          setCost({ toolCosts, mcpServerCount });
        }
        setCatalogPreview(isCatalogPreview(preview) ? preview : null);
      } catch (error) {
        if (!controller.signal.aborted) {
          console.error('Failed to evaluate the context cost of the draft', error);
        }
      } finally {
        if (!controller.signal.aborted) {
          setAnsweredBody(requestBody);
        }
      }
    }, ESTIMATE_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [estimate, requestBody]);

  const isEvaluating = estimate && answeredBody !== requestBody;

  const staleCoreSkills = useMemo(
    () =>
      skillIds.filter((id) => {
        if (!(skillConfigs[id]?.is_core ?? false)) {
          return false;
        }
        return enabledSkills.find((skill) => skill.id === id)?.usage_stats?.lifecycle_status === 'stale';
      }),
    [skillIds, skillConfigs, enabledSkills],
  );

  const handleSmartPrune = useCallback(async () => {
    if (isSmartPruning) {
      return;
    }
    setIsSmartPruning(true);
    try {
      toast({ title: tPanel('contextCost.smartPruneRunning') });
      const result = await runCuratorSweep();
      toast({
        title: tPanel('contextCost.smartPruneSuccess', {
          stale: result.stale_count,
          archived: result.archived_count,
        }),
      });
      if (onRefreshSkills) {
        await onRefreshSkills();
      }
    } catch (error) {
      console.error('Curator sweep failed', error);
      toast({ title: tPanel('contextCost.smartPruneFailed'), variant: 'destructive' });
    } finally {
      setIsSmartPruning(false);
    }
  }, [isSmartPruning, onRefreshSkills, tPanel]);

  return {
    ...cost,
    catalogPreview,
    isEvaluating,
    staleCoreSkills,
    isSmartPruning,
    handleSmartPrune,
  };
}
