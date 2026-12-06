/**
 * 技能治理 API：后台评审草稿、curator 生命周期、健康诊断、合并、集体同步、预置技能更新。
 *
 * [INPUT]
 * @/lib/api::apiRequest (POS: frontend API request helper)
 *
 * [OUTPUT]
 * 草稿/Curator/Doctor/Consolidation/Sync DTO 与对应 `/skills/drafts|curator|sync` API 函数；预置技能重置与接受上游 API。
 *
 * [POS]
 * Frontend 技能治理 client。`/skills/drafts`、`/skills/curator/*`、`/skills/sync/*` REST 契约。
 */

import { apiRequest } from '@/lib/api';
import type { SkillLifecycleAction, SkillLifecycleStatus } from '@/store/skill/types';

const SKILLS_API_PREFIX = '/skills';

// ========== Skill Drafts API (Background Review) ==========

export interface SkillDraft {
  id: string;
  agent_id: string;
  chat_id: string | null;
  draft_type: string;
  name: string | null;
  description: string | null;
  trigger_condition: string | null;
  skill_steps: string | null;
  content: string | null;
  status: 'PENDING_REVIEW' | 'APPROVED' | 'REJECTED' | 'FAILED_SCAN' | 'AUTO_APPLIED' | 'BLOCKED_LOCKED';
  reviewed_at: string | null;
  created_at: string;
}

export interface SkillDraftListResponse {
  drafts: SkillDraft[];
  total: number;
}

export interface UnreviewedCountResponse {
  unreviewed_count: number;
}

export async function listSkillDrafts(
  status?: 'PENDING_REVIEW' | 'APPROVED' | 'REJECTED',
  limit: number = 50,
  offset: number = 0,
): Promise<SkillDraftListResponse> {
  const params = new URLSearchParams();
  if (status) {
    params.append('status', status);
  }
  params.append('limit', String(limit));
  params.append('offset', String(offset));
  return apiRequest<SkillDraftListResponse>(`${SKILLS_API_PREFIX}/drafts?${params}`);
}

export async function getSkillDraft(draftId: string): Promise<SkillDraft> {
  return apiRequest<SkillDraft>(`${SKILLS_API_PREFIX}/drafts/${draftId}`);
}

export async function getUnreviewedDraftCount(): Promise<UnreviewedCountResponse> {
  return apiRequest<UnreviewedCountResponse>(`${SKILLS_API_PREFIX}/drafts/unreviewed/count`);
}

export interface ApproveDraftResult {
  id: string;
  status: string;
  materialized?: boolean;
  materialized_type?: 'skill' | 'memory';
  skill_name?: string;
  saved_path?: string;
  memory_id?: string;
  error?: string;
}

export async function approveSkillDraft(
  draftId: string,
  skillName?: string,
  scopeAgentId?: string,
): Promise<ApproveDraftResult> {
  return apiRequest<ApproveDraftResult>(`${SKILLS_API_PREFIX}/drafts/${draftId}/approve`, {
    method: 'POST',
    body: JSON.stringify({ skill_name: skillName, scope_agent_id: scopeAgentId }),
  });
}

export async function rejectSkillDraft(draftId: string): Promise<{ id: string; status: string }> {
  return apiRequest(`${SKILLS_API_PREFIX}/drafts/${draftId}/reject`, { method: 'POST' });
}

// ========== Curator API ==========

export interface LifecycleActionResponse {
  skill_name: string;
  action: string;
  new_status: SkillLifecycleStatus;
  pinned: boolean;
}

export interface CuratorConfigResponse {
  enabled: boolean;
  interval_hours: number;
  stale_after_days: number;
  archive_after_days: number;
  grace_period_days: number;
  min_success_rate: number;
  protect_installed_skills: boolean;
  consolidation_enabled: boolean;
  consolidation_min_cluster_size: number;
}

/** Why the sweep moved a skill; `stale`, `archive` and `inactive` all mean it went unused past a threshold. */
export type CuratorTransitionReason = 'inactive' | 'stale' | 'archive' | 'low_quality' | 'lru_eviction';

export interface CuratorTransition {
  skill_name: string;
  from_status: string;
  to_status: 'stale' | 'archived';
  reason: CuratorTransitionReason;
}

export interface CuratorRunResponse {
  skills_scanned: number;
  total_transitions: number;
  stale_count: number;
  archived_count: number;
  skipped_pinned: number;
  skipped_protected: number;
  transitions: CuratorTransition[];
}

export async function updateSkillLifecycle(
  skillName: string,
  action: SkillLifecycleAction,
): Promise<LifecycleActionResponse> {
  return apiRequest<LifecycleActionResponse>(`${SKILLS_API_PREFIX}/curator/${skillName}/lifecycle`, {
    method: 'PATCH',
    body: JSON.stringify({ action }),
  });
}

export async function getCuratorConfig(): Promise<CuratorConfigResponse> {
  return apiRequest<CuratorConfigResponse>(`${SKILLS_API_PREFIX}/curator/config`);
}

export async function updateCuratorConfig(updates: Partial<CuratorConfigResponse>): Promise<CuratorConfigResponse> {
  return apiRequest<CuratorConfigResponse>(`${SKILLS_API_PREFIX}/curator/config`, {
    method: 'PATCH',
    body: JSON.stringify(updates),
  });
}

export async function runCuratorSweep(): Promise<CuratorRunResponse> {
  return apiRequest<CuratorRunResponse>(`${SKILLS_API_PREFIX}/curator/run`, {
    method: 'POST',
  });
}

export interface CuratorHistoryEntry {
  timestamp: string;
  trigger: 'manual' | 'background';
  skills_scanned: number;
  total_transitions: number;
  stale_count: number;
  archived_count: number;
  /** Skills left alone because the user pinned them. */
  skipped_pinned: number;
  /** Skills left alone because an agent, scheduled task or Kanban task depends on them. */
  skipped_protected: number;
  transitions: CuratorTransition[];
}

export async function getCuratorHistory(limit: number = 10): Promise<CuratorHistoryEntry[]> {
  return apiRequest<CuratorHistoryEntry[]>(`${SKILLS_API_PREFIX}/curator/history?limit=${limit}`);
}

// --- Skill Health Doctor Diagnostics API ---

interface SkillDoctorFindingBase {
  skill_name: string;
  severity: 'critical' | 'warning' | 'info';
  call_count: number;
  success_rate: number;
  pinned: boolean;
  /** An agent profile or cron job still references the skill, so the server refuses to archive it. */
  bound: boolean;
}

/** The server sends a type code plus its parameters; the UI phrases each finding in the user's language. */
export type SkillDoctorFindingItem = SkillDoctorFindingBase &
  (
    | { finding_type: 'wrong_but_frequent'; details: { observed_count: number } }
    | { finding_type: 'stale_pinned'; details: { days_inactive: number } }
  );

export interface SkillDoctorDiagnosticsResponse {
  findings: SkillDoctorFindingItem[];
  health_score: number;
}

export interface SkillRemediationResponse {
  success: boolean;
  skill_name?: string;
  action?: string;
  new_status?: string;
  pinned?: boolean;
  call_count?: number;
  error?: string;
}

export async function getSkillDiagnostics(): Promise<SkillDoctorDiagnosticsResponse> {
  return apiRequest<SkillDoctorDiagnosticsResponse>(`${SKILLS_API_PREFIX}/curator/diagnostics`);
}

export type SkillRemediationAction = 'unpin_and_archive' | 'archive' | 'reset_stats';

export async function remediateSkillFinding(
  skillName: string,
  action: SkillRemediationAction,
): Promise<SkillRemediationResponse> {
  return apiRequest<SkillRemediationResponse>(`${SKILLS_API_PREFIX}/curator/remediate`, {
    method: 'POST',
    body: JSON.stringify({ skill_name: skillName, action }),
  });
}

// --- Consolidation (Umbrella Merge) API ---

export interface ConsolidationAction {
  action_type: string;
  target_skill: string;
  source_skills: string[];
  reasoning: string;
}

export interface ConsolidationPreviewResponse {
  actions: ConsolidationAction[];
  total_skills_affected: number;
  estimated_reduction: number;
  plan_token: string;
}

export interface ConsolidationExecuteResponse {
  success_count: number;
  failure_count: number;
  total_archived: number;
  total_created: number;
  net_reduction: number;
  summary: string;
}

export async function getConsolidationPreview(): Promise<ConsolidationPreviewResponse> {
  return apiRequest<ConsolidationPreviewResponse>(`${SKILLS_API_PREFIX}/curator/consolidation/preview`, {
    method: 'POST',
  });
}

export async function executeConsolidation(planToken: string): Promise<ConsolidationExecuteResponse> {
  return apiRequest<ConsolidationExecuteResponse>(`${SKILLS_API_PREFIX}/curator/consolidation/execute`, {
    method: 'POST',
    body: JSON.stringify({ plan_token: planToken }),
  });
}

// --- Collective Skill Sync ---

export interface SkillSyncStatus {
  enabled: boolean;
  last_sync_at: string | null;
  pending_push_count: number;
  pending_pull_count: number;
  is_syncing: boolean;
}

export interface SkillSyncTriggerResult {
  success: boolean;
  push_count: number;
  pull_new: number;
  pull_updated: number;
  error: string;
}

export async function getSkillSyncStatus(): Promise<SkillSyncStatus> {
  return apiRequest<SkillSyncStatus>(`${SKILLS_API_PREFIX}/sync/status`);
}

export async function triggerSkillSync(): Promise<SkillSyncTriggerResult> {
  return apiRequest<SkillSyncTriggerResult>(`${SKILLS_API_PREFIX}/sync/trigger`, {
    method: 'POST',
  });
}

// --- Prebuilt Skill Update Management ---

interface PrebuiltActionResult {
  status: string;
  message: string;
  pre_replace_batch_id?: string | null;
  snapshot_truncated?: boolean;
}

export async function resetPrebuiltToDefault(skillId: string): Promise<PrebuiltActionResult> {
  return apiRequest<PrebuiltActionResult>(`${SKILLS_API_PREFIX}/${skillId}/reset-to-default`, {
    method: 'POST',
  });
}

export async function acceptPrebuiltUpstream(skillId: string): Promise<PrebuiltActionResult> {
  return apiRequest<PrebuiltActionResult>(`${SKILLS_API_PREFIX}/${skillId}/accept-upstream`, {
    method: 'POST',
  });
}
