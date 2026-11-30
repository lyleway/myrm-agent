/**
 * [INPUT]
 * - @/services/kanban::race* (POS: 赛马 API：车道、估算、启动、选胜者、改动文件)
 * - @/store/useAgentStore、@/components/agent/builtin-agent-i18n (POS: 车道 Agent 名称)
 * - ./kanban-styles::STATUS_DOT (POS: 状态圆点样式)
 * - ./KanbanExecutorSelect、./useRunnableExternalAgents (POS: 每条车道的执行者：跟随任务，或交给用户的外部 Agent)
 * - ./RaceLaneCompare (POS: 车道的改动文件与差异)
 * - @/components/features/artifacts/renderers/DiffPreview (POS: 文件差异视图，选中文件时才加载)
 *
 * [OUTPUT]
 * - RaceSection (default): 「赛马」区块：对同一任务并行起 2 到 5 条车道（可带指令变体、可各自交给不同的外部 Agent，需确认成本），查看各车道结果与改动文件差异，选定胜者
 *
 * [POS]
 * 任务抽屉里的赛马面板；只有 backlog / ready、已有分支且只在一个仓库里工作的任务能发起（赛马在一个仓库里比较各车道的改动）。
 * 有活跃车道时每 8 秒刷新，同时响应 kanban-task-updated 事件。
 */
'use client';

import { useCallback, useEffect, useState } from 'react';
import { cn } from '@/lib/utils/classnameUtils';
import type { KanbanTask } from '@/services/kanban';
import { raceDecide, raceEstimate, raceLanes, raceStart, type RaceEstimate, type RaceLane } from '@/services/kanban';
import useAgentStore from '@/store/useAgentStore';
import { getBuiltinAgentName } from '@/components/agent/builtin-agent-i18n';
import { useLocale } from 'next-intl';
import { STATUS_DOT } from './kanban-styles';
import KanbanExecutorSelect from './KanbanExecutorSelect';
import RaceLaneCompare from './RaceLaneCompare';
import { executorChoices, useRunnableExternalAgents } from './useRunnableExternalAgents';

interface RaceSectionProps {
  boardId: string;
  task: KanbanTask;
  onChanged: () => void;
  t: (key: string, values?: Record<string, string | number>) => string;
}

const LETTERS = ['A', 'B', 'C', 'D', 'E'];

const ERROR_KEY_BY_CODE: Record<string, string> = {
  race_requires_branch: 'raceNeedsBranch',
  race_single_repository: 'raceSingleRepo',
  bad_lane_count: 'raceErrorBadCount',
  insufficient_slots: 'raceErrorSlots',
  race_in_progress: 'raceErrorInProgress',
  cost_confirmation_required: 'raceErrorConfirm',
  winner_not_reviewable: 'raceErrorReviewable',
  race_parent_not_ready: 'raceErrorParentReady',
};

function raceErrorKey(err: unknown): string {
  const code = (err as { businessCode?: unknown }).businessCode;
  if (typeof code === 'string' && ERROR_KEY_BY_CODE[code]) {
    return ERROR_KEY_BY_CODE[code];
  }
  return 'raceErrorGeneric';
}

function LaneAgentName({
  agentId,
  externalAgent,
}: {
  agentId: string | null | undefined;
  externalAgent: string | null | undefined;
}) {
  const locale = useLocale();
  const agents = useAgentStore((s) => s.agents);
  const fetchAgents = useAgentStore((s) => s.fetchAgents);
  useEffect(() => {
    if (agentId) {
      fetchAgents();
    }
  }, [agentId, fetchAgents]);
  if (externalAgent) {
    return <span>{externalAgent}</span>;
  }
  if (!agentId) {
    return <span className="text-muted-foreground">—</span>;
  }
  const agent = agents.find((a) => a.id === agentId);
  return <span>{agent ? getBuiltinAgentName(agent.id, agent.name, locale) : agentId}</span>;
}

export default function RaceSection({ boardId, task, onChanged, t }: RaceSectionProps) {
  const [lanes, setLanes] = useState<RaceLane[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [laneCount, setLaneCount] = useState(3);
  const [variants, setVariants] = useState<string[]>(['', '', '', '', '']);
  // A lane left on "same as the task" runs on whatever the task runs on; one with an agent runs on that external agent.
  const [executors, setExecutors] = useState<string[]>(['', '', '', '', '']);
  const runnableAgents = useRunnableExternalAgents().agents;
  const [estimate, setEstimate] = useState<RaceEstimate | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [starting, setStarting] = useState(false);
  const [deciding, setDeciding] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await Promise.resolve(raceLanes(boardId, task.task_id));
      setLanes(res.lanes);
    } catch {
      setLanes([]);
    } finally {
      setLoading(false);
    }
  }, [boardId, task.task_id]);

  useEffect(() => {
    setLanes(null);
    setEstimate(null);
    setConfirmed(false);
    setError(null);
    load();
  }, [load]);

  const hasLiveLanes =
    lanes !== null &&
    lanes.some((lane) => lane.status === 'ready' || lane.status === 'running' || lane.status === 'blocked');

  useEffect(() => {
    const onEvent = (e: Event) => {
      const detail = (e as CustomEvent).detail as { board_id?: string } | undefined;
      if (!detail?.board_id || detail.board_id === boardId) {
        load();
      }
    };
    window.addEventListener('kanban-task-updated', onEvent);
    return () => window.removeEventListener('kanban-task-updated', onEvent);
  }, [boardId, load]);

  useEffect(() => {
    if (!hasLiveLanes) {
      return;
    }
    const interval = setInterval(load, 8000);
    return () => clearInterval(interval);
  }, [hasLiveLanes, load]);

  useEffect(() => {
    if (lanes !== null && lanes.length > 0) {
      return;
    }
    let cancelled = false;
    Promise.resolve(raceEstimate(boardId, task.task_id, laneCount))
      .then((est) => {
        if (!cancelled) {
          setEstimate(est);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setEstimate(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [boardId, task.task_id, laneCount, lanes]);

  const handleStart = async () => {
    if (!confirmed || starting) {
      return;
    }
    setStarting(true);
    setError(null);
    try {
      await raceStart(boardId, task.task_id, {
        lanes: Array.from({ length: laneCount }, (_, i) => ({
          instruction_variant: variants[i] || undefined,
          external_agent: executors[i] || undefined,
        })),
        confirm_cost: true,
      });
      setConfirmed(false);
      await load();
      onChanged();
    } catch (err) {
      setError(raceErrorKey(err));
    } finally {
      setStarting(false);
    }
  };

  const handleDecide = async (winnerId: string) => {
    if (deciding) {
      return;
    }
    setDeciding(winnerId);
    setError(null);
    try {
      await raceDecide(boardId, task.task_id, { winner_task_id: winnerId });
      await load();
      onChanged();
    } catch (err) {
      setError(raceErrorKey(err));
    } finally {
      setDeciding(null);
    }
  };

  const decided =
    lanes !== null &&
    lanes.length > 0 &&
    lanes.every((lane) => lane.status === 'completed' || lane.status === 'archived');
  const spansRepos = (task.extra_repos?.length ?? 0) > 0;
  const canStart = Boolean(task.branch) && !spansRepos && (task.status === 'backlog' || task.status === 'ready');

  return (
    <div className="px-4 py-3 border-b" data-testid="race-section">
      <h4 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{t('raceTitle')}</h4>

      {loading && <p className="text-xs text-muted-foreground mt-2">{t('loading')}</p>}
      {error && <p className="text-xs text-destructive-text mt-2">{error}</p>}

      {!loading && lanes !== null && lanes.length > 0 && (
        <div className="mt-2 space-y-2">
          {lanes.map((lane) => (
            <div key={lane.task_id} className="rounded-md border border-border p-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span
                    className={cn('w-2 h-2 rounded-full shrink-0', STATUS_DOT[lane.status] ?? 'bg-muted-foreground/50')}
                  />
                  <span className="text-xs font-medium truncate">{lane.title}</span>
                </div>
                <span className="text-[11px] text-muted-foreground shrink-0">
                  {lane.total_tokens > 0 ? t('raceTokens', { count: lane.total_tokens }) : ''}
                </span>
              </div>
              <div className="text-[11px] text-muted-foreground mt-1">
                <LaneAgentName agentId={lane.agent_id} externalAgent={lane.external_agent} />
                {lane.branch ? ` · ${lane.branch}` : ''}
              </div>
              {lane.result && (
                <details className="mt-1.5">
                  <summary className="text-[11px] text-primary cursor-pointer">{t('raceViewResult')}</summary>
                  <p className="text-xs whitespace-pre-wrap mt-1 max-h-40 overflow-y-auto">{lane.result}</p>
                </details>
              )}
              <RaceLaneCompare boardId={boardId} parentTaskId={task.task_id} lane={lane} t={t} />
              {lane.status === 'in_review' && !decided && (
                <button
                  type="button"
                  disabled={deciding !== null}
                  onClick={() => handleDecide(lane.task_id)}
                  className="mt-2 text-[11px] font-medium px-2.5 py-1 rounded-md bg-primary text-primary-foreground disabled:opacity-50"
                >
                  {deciding === lane.task_id ? t('raceDeciding') : t('racePickWinner')}
                </button>
              )}
            </div>
          ))}
          {decided && <p className="text-[11px] text-muted-foreground">{t('raceDecided')}</p>}
        </div>
      )}

      {!loading && lanes !== null && lanes.length === 0 && (
        <>
          {!canStart && (
            <p className="text-xs text-muted-foreground mt-2">{t(spansRepos ? 'raceSingleRepo' : 'raceNeedsBranch')}</p>
          )}
          {canStart && (
            <div className="mt-2 space-y-2">
              <label className="flex items-center gap-2 text-xs">
                <span className="text-muted-foreground">{t('raceLaneCount')}</span>
                <select
                  value={laneCount}
                  onChange={(e) => setLaneCount(Number(e.target.value))}
                  className="bg-background border border-border rounded-md text-xs px-1.5 py-1"
                >
                  {[2, 3, 4, 5].map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
              {Array.from({ length: laneCount }, (_, i) => {
                const choices = executorChoices(runnableAgents, executors[i]);
                return (
                  <div key={i} className="flex flex-col gap-1.5 sm:flex-row">
                    <input
                      value={variants[i]}
                      onChange={(e) => {
                        const next = [...variants];
                        next[i] = e.target.value;
                        setVariants(next);
                      }}
                      placeholder={t('raceVariantPlaceholder', { letter: LETTERS[i] })}
                      className="w-full bg-background border border-border rounded-md text-xs px-2 py-1.5 placeholder:text-muted-foreground/60"
                    />
                    {choices.length > 0 && (
                      <KanbanExecutorSelect
                        choices={choices}
                        value={executors[i]}
                        emptyLabel={t('raceLaneExecutorInherit')}
                        ariaLabel={t('raceLaneExecutor', { letter: LETTERS[i] })}
                        onChange={(value) => setExecutors((prev) => prev.map((v, k) => (k === i ? value : v)))}
                        className="bg-background border border-border rounded-md text-xs px-1.5 py-1.5 sm:w-44 sm:shrink-0"
                        testId={`race-lane-executor-${i}`}
                      />
                    )}
                  </div>
                );
              })}
              {estimate && (
                <p className="text-[11px] text-muted-foreground">
                  {t('raceEstimate', {
                    total: estimate.total_tokens,
                    lanes: estimate.lanes,
                  })}
                </p>
              )}
              <label className="flex items-start gap-2 text-xs cursor-pointer">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                  className="mt-0.5"
                />
                <span>{t('raceConfirmCost')}</span>
              </label>
              <button
                type="button"
                disabled={!confirmed || starting}
                onClick={handleStart}
                className="text-xs font-medium px-3 py-1.5 rounded-md bg-primary text-primary-foreground disabled:opacity-50"
              >
                {starting ? t('raceStarting') : t('raceStart')}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
