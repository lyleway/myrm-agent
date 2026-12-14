export const GOAL_STATUSES = [
  'queued',
  'active',
  'pending_approval',
  'paused',
  'wait',
  'budget_limited',
  'complete',
  'cancelled',
  'needs_human_review',
] as const;

export type GoalStatus = (typeof GOAL_STATUSES)[number];

export function isGoalStatus(value: unknown): value is GoalStatus {
  return typeof value === 'string' && (GOAL_STATUSES as readonly string[]).includes(value);
}

export type GoalAction = 'pause' | 'resume' | 'cancel' | 'approve' | 'reject' | 'unwait';

export interface AcceptanceResultItem {
  label: string;
  passed: boolean;
  duration_ms: number;
  reason?: string;
  error_logs?: string;
}

export interface AcceptanceHistoryEntry {
  timestamp: string;
  results: AcceptanceResultItem[];
}

/** The goal is held (WAIT) or stopped (PAUSED) by the model provider's usage limit. */
export interface GoalUsageLimit {
  /** ISO-8601 instant the limit reopens; absent when the provider gave no boundary. */
  resumeAt?: string;
}

/** A subgoal as the server lists it; `created_at` is what a removal names, so a list that changed since is refused. */
export interface GoalSubgoal {
  text: string;
  created_at: string;
}

export interface GoalState {
  goalId: string;
  objective: string;
  uiSummary?: string;
  status: GoalStatus;
  tokensUsed: number;
  timeUsedSeconds: number;
  costUsd?: number;
  turnsUsed?: number;
  budget?: {
    maxTokens?: number;
    maxUsd?: number;
    maxTimeSeconds?: number;
    maxTurns?: number;
    convergenceWindow?: number;
    loopOnPause?: boolean;
    maxLoopRestarts?: number;
  };
  noProgressStreak?: number;
  loopRestarts?: number;
  verdict?: string;
  reason?: string;
  usageLimit?: GoalUsageLimit;
  constraints?: string[];
  acceptanceCriteria?: { type: string; command?: string; criteria?: string }[];
  acceptanceResults?: AcceptanceResultItem[];
  acceptanceHistory?: AcceptanceHistoryEntry[];
  checkpointMode?: 'none' | 'per_todo';
  subgoals?: GoalSubgoal[];
  deliverables?: { id: string; filename: string }[];
  executionSummary?: {
    files_modified: string[];
    verifications: { cmd: string; passed: boolean }[];
    browser_checks: number;
    total_tokens: number;
    total_cost_usd: number;
    execution_duration_s: number;
    turns_used: number;
  };
}
