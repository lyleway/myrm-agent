/**
 * [INPUT]
 * - lib/utils/subagentTree::{fmtCost, treeTotals} (POS: 子智能体树汇总)
 * - lucide-react icons (POS: 排序筛选与视图切换图标)
 *
 * [OUTPUT]
 * - SortFilterBar / HeaderSummary / ViewTab: 子智能体面板的排序筛选条、汇总头与视图页签
 *
 * [POS]
 * SubagentDashboard 的纯展示控件，把标题区的交互与图标从数据/副作用逻辑中拆出。
 */

import { useMemo } from 'react';
import { useTranslations } from 'use-intl';
import { ArrowUpDown, Filter, Network } from 'lucide-react';
import { fmtCost, treeTotals, type TreeNode } from '@/lib/utils/subagent/subagentTree';

export type SortMode = 'spawn' | 'busiest' | 'slowest' | 'status';
export type FilterMode = 'all' | 'running' | 'failed' | 'leaf';

const SORT_OPTIONS: { value: SortMode; labelKey: string }[] = [
  { value: 'spawn', labelKey: 'sortSpawn' },
  { value: 'busiest', labelKey: 'sortBusiest' },
  { value: 'slowest', labelKey: 'sortSlowest' },
  { value: 'status', labelKey: 'sortStatus' },
];

const FILTER_OPTIONS: { value: FilterMode; labelKey: string }[] = [
  { value: 'all', labelKey: 'filterAll' },
  { value: 'running', labelKey: 'filterRunning' },
  { value: 'failed', labelKey: 'filterFailed' },
  { value: 'leaf', labelKey: 'filterLeaf' },
];

export const SortFilterBar = ({
  sort,
  onSortChange,
  filter,
  onFilterChange,
}: {
  sort: SortMode;
  onSortChange: (s: SortMode) => void;
  filter: FilterMode;
  onFilterChange: (f: FilterMode) => void;
}) => {
  const t = useTranslations('subagentDashboard');
  return (
  <div className="flex items-center gap-1.5 flex-wrap">
    <ArrowUpDown className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
    {SORT_OPTIONS.map((opt) => (
      <button
        key={opt.value}
        data-testid={`subagent-sort-${opt.value}`}
        onClick={() => onSortChange(opt.value)}
        className={`px-2 py-0.5 text-[11px] rounded-full border transition-colors ${
          sort === opt.value
            ? 'bg-primary text-primary-foreground border-primary'
            : 'bg-transparent text-muted-foreground border-border/50 hover:bg-muted'
        }`}
      >
        {t(opt.labelKey)}
      </button>
    ))}
    <span className="mx-1 text-border">|</span>
    <Filter className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
    {FILTER_OPTIONS.map((opt) => (
      <button
        key={opt.value}
        data-testid={`subagent-filter-${opt.value}`}
        onClick={() => onFilterChange(opt.value)}
        className={`px-2 py-0.5 text-[11px] rounded-full border transition-colors ${
          filter === opt.value
            ? 'bg-primary text-primary-foreground border-primary'
            : 'bg-transparent text-muted-foreground border-border/50 hover:bg-muted'
        }`}
      >
        {t(opt.labelKey)}
      </button>
    ))}
  </div>
  );
};

export const HeaderSummary = ({ nodes }: { nodes: TreeNode[] }) => {
  const t = useTranslations('subagentDashboard');
  const totals = useMemo(() => treeTotals(nodes), [nodes]);
  if (totals.totalAgents === 0) {
    return null;
  }

  const parts: string[] = [];
  parts.push(`${totals.totalAgents} ${t('agents')}`);
  if (totals.activeCount > 0) {
    parts.push(`${totals.activeCount} ${t('active')}`);
  }
  if (totals.failedCount > 0) {
    parts.push(`${totals.failedCount} ${t('failed')}`);
  }
  const cost = fmtCost(totals.totalCostUsd);
  if (cost) {
    parts.push(cost);
  }
  if (totals.modelMix.length > 0) {
    parts.push(totals.modelMix.map((m) => `${m.model}×${m.count}`).join(' '));
  }

  return <div className="text-[11px] text-muted-foreground mt-0.5">{parts.join(' · ')}</div>;
};

export const ViewTab = ({
  active,
  onClick,
  icon: Icon,
  label,
  testId,
}: {
  active: boolean;
  onClick: () => void;
  icon: typeof Network;
  label: string;
  testId: string;
}) => (
  <button
    data-testid={testId}
    onClick={onClick}
    className={`flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-full border transition-colors ${
      active
        ? 'bg-primary text-primary-foreground border-primary'
        : 'bg-transparent text-muted-foreground border-border/50 hover:bg-muted'
    }`}
  >
    <Icon className="w-3.5 h-3.5" />
    {label}
  </button>
);
