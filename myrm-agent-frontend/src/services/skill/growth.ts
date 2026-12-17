/**
 * [INPUT]
 * @/lib/api::apiRequest (POS: frontend API request helper)
 * ./curation::approveSkillDraft,rejectSkillDraft (POS: 技能审批 API)
 * ./growthWire (POS: growth REST 线上契约类型)
 *
 * [OUTPUT]
 * SkillGrowthCase/Summary/Audit DTO 与 `/skill-growth/*` cases/detail/stats/audit API；`/evolution/*` 审批、修订、回滚 API。
 *
 * [POS]
 * 技能进化（growth）客户端。`/skill-growth/*` REST 契约。
 */

import { apiRequest } from '@/lib/api';
import { approveSkillDraft, rejectSkillDraft } from './curation';
import type {
  RuntimeFailureEvidence,
  SecurityScanSummaryDto,
  SkillGrowthAuditApiItem,
  SkillGrowthAuditApiResponse,
  SkillGrowthAuditStatsApiResponse,
  SkillGrowthCaseApiResponse,
  SkillGrowthCaseDetailApiItem,
  SkillGrowthCaseSummaryApiItem,
  SkillGrowthSource,
  SkillGrowthStatsApiResponse,
  SkillGrowthStatus,
  VerificationProofDto,
} from './growthWire';

export type {
  RuntimeFailureEvidence,
  SecurityScanFindingDetailDto,
  SecurityScanSummaryDto,
  SkillGrowthSource,
  SkillGrowthStatus,
  VerificationProofDto,
} from './growthWire';

export interface SkillGrowthCaseSummary {
  id: string;
  source: SkillGrowthSource;
  status: SkillGrowthStatus;
  skillName: string;
  skillId: string | null;
  growthType: string;
  title: string;
  summary: string;
  description: string | null;
  confidence: number | null;
  applyStatus: string | null;
  applyError: string | null;
  reasonCode: string | null;
  remediation: string | null;
  runtimeFailure: RuntimeFailureEvidence | null;
  chatId: string | null;
  hasDiff: boolean;
  hasTrajectory: boolean;
  hasTriggerCondition: boolean;
  hasSkillSteps: boolean;
  createdAt: string;
  impactedDependents: string[];
  verificationProof: VerificationProofDto | null;
  targetLayer?: string | null;
  targetPathology?: string | null;
  securityScanSummary?: SecurityScanSummaryDto | null;
}

export interface SkillGrowthCaseDetail extends SkillGrowthCaseSummary {
  triggerCondition: string | null;
  skillSteps: string | null;
  originalContent: string | null;
  proposedContent: string | null;
  trajectory: string | null;
}

/** @deprecated Use SkillGrowthCaseSummary for lists; detail fields load on demand. */
export type SkillGrowthCase = SkillGrowthCaseDetail;

export interface SkillGrowthSummary {
  total: number;
  pendingReview: number;
  autoApplied: number;
  blocked: number;
}

export interface SkillGrowthAuditEntry {
  eventId: string;
  caseId: string;
  source: SkillGrowthSource;
  status: SkillGrowthStatus;
  skillName: string;
  skillId: string | null;
  growthType: string;
  reason: string;
  confidence: number | null;
  severity: string | null;
  reasonCode: string | null;
  remediation: string | null;
  createdAt: string;
}

export interface SkillGrowthActionResult {
  status: string;
  skill_id?: string | null;
  apply_status?: string | null;
  apply_error?: string | null;
  reason_code?: string | null;
  remediation?: string | null;
}

export interface SkillGrowthAuditBucket {
  key: string;
  count: number;
  percentage: number;
}

export interface SkillGrowthAuditSkillBucket {
  skillName: string;
  skillId: string | null;
  count: number;
  percentage: number;
}

export interface SkillGrowthAuditStats {
  totalEvents: number;
  avgConfidence: number;
  byStatus: SkillGrowthAuditBucket[];
  topSkills: SkillGrowthAuditSkillBucket[];
  timeRangeDays: number;
}

function mapSummary(item: SkillGrowthCaseSummaryApiItem): SkillGrowthCaseSummary {
  return {
    id: item.id,
    source: item.source,
    status: item.status,
    skillName: item.skill_name,
    skillId: item.skill_id,
    growthType: item.growth_type,
    title: item.title,
    summary: item.summary,
    description: item.description,
    confidence: item.confidence,
    applyStatus: item.apply_status,
    applyError: item.apply_error,
    reasonCode: item.reason_code,
    remediation: item.remediation,
    runtimeFailure: item.runtime_failure,
    chatId: item.chat_id,
    hasDiff: item.has_diff,
    hasTrajectory: item.has_trajectory,
    hasTriggerCondition: item.has_trigger_condition,
    hasSkillSteps: item.has_skill_steps,
    createdAt: item.created_at,
    impactedDependents: item.impacted_dependents ?? [],
    verificationProof: item.verification_proof ?? null,
    targetLayer: item.target_layer ?? null,
    targetPathology: item.target_pathology ?? null,
    securityScanSummary: item.security_scan_summary ?? null,
  };
}

function mapDetail(item: SkillGrowthCaseDetailApiItem): SkillGrowthCaseDetail {
  return {
    ...mapSummary(item),
    triggerCondition: item.trigger_condition,
    skillSteps: item.skill_steps,
    originalContent: item.original_content,
    proposedContent: item.proposed_content,
    trajectory: item.trajectory,
  };
}

function mapAuditEntry(item: SkillGrowthAuditApiItem): SkillGrowthAuditEntry {
  return {
    eventId: item.event_id,
    caseId: item.case_id,
    source: item.source,
    status: item.status,
    skillName: item.skill_name,
    skillId: item.skill_id,
    growthType: item.growth_type,
    reason: item.reason,
    confidence: item.confidence,
    severity: item.severity,
    reasonCode: item.reason_code,
    remediation: item.remediation,
    createdAt: item.created_at,
  };
}

function sortByCreatedAtDesc<T extends { createdAt: string }>(items: T[]): T[] {
  return [...items].sort((left, right) => {
    return new Date(right.createdAt).getTime() - new Date(left.createdAt).getTime();
  });
}

export interface SkillGrowthCaseListResult {
  items: SkillGrowthCaseSummary[];
  total: number;
}

export async function listSkillGrowthCases(limit: number = 50): Promise<SkillGrowthCaseListResult> {
  const response = await apiRequest<SkillGrowthCaseApiResponse>(`/skill-growth/cases?limit=${limit}`);
  return {
    items: sortByCreatedAtDesc(response.items.map(mapSummary)),
    total: response.total,
  };
}

export async function getSkillGrowthCaseDetail(caseId: string): Promise<SkillGrowthCaseDetail> {
  const response = await apiRequest<SkillGrowthCaseDetailApiItem>(`/skill-growth/cases/${encodeURIComponent(caseId)}`);
  return mapDetail(response);
}

export async function getSkillGrowthSummary(): Promise<SkillGrowthSummary> {
  const response = await apiRequest<SkillGrowthStatsApiResponse>('/skill-growth/stats');
  return {
    total: response.total,
    pendingReview: response.pending_review,
    autoApplied: response.auto_applied,
    blocked: response.blocked,
  };
}

export async function approveSkillGrowthCase(item: SkillGrowthCaseSummary): Promise<SkillGrowthActionResult> {
  if (item.source === 'draft') {
    const draftId = item.id.replace('draft:', '');
    const response = await approveSkillDraft(draftId, item.skillName);
    return {
      status: response.status,
      skill_id: null,
      apply_status: response.materialized === false ? 'FAILED' : 'APPLIED',
      apply_error: response.error ?? null,
      remediation: response.error ?? null,
    };
  }

  const evolutionId = item.id.replace('evolution:', '');
  return apiRequest<SkillGrowthActionResult>(`/evolution/pending/${evolutionId}/approve`, { method: 'POST' });
}

export async function rejectSkillGrowthCase(
  item: SkillGrowthCaseSummary,
  reason?: string,
): Promise<SkillGrowthActionResult> {
  if (item.source === 'draft') {
    const draftId = item.id.replace('draft:', '');
    const response = await rejectSkillDraft(draftId);
    return { status: response.status, apply_status: null, remediation: null };
  }

  const evolutionId = item.id.replace('evolution:', '');
  return apiRequest<SkillGrowthActionResult>(`/evolution/pending/${evolutionId}/reject`, {
    method: 'POST',
    body: JSON.stringify({ reason: reason ?? null }),
  });
}

export interface SkillGrowthReviseResult {
  status: string;
  skill_id: string | null;
  reason_code: string | null;
  remediation: string | null;
}

export async function reviseSkillGrowthCase(
  item: SkillGrowthCaseSummary,
  evolvedContent: string,
): Promise<SkillGrowthReviseResult> {
  const evolutionId = item.id.replace('evolution:', '');
  return apiRequest<SkillGrowthReviseResult>(`/evolution/pending/${evolutionId}/revise`, {
    method: 'PATCH',
    body: JSON.stringify({ evolved_content: evolvedContent }),
  });
}

/** Restores the skill version an applied evolution replaced. Callers own the failure toast. */
export async function rollbackSkillEvolution(evolutionId: string): Promise<void> {
  await apiRequest(`/evolution/${encodeURIComponent(evolutionId)}/rollback`, { method: 'POST', silent: true });
}

export async function listSkillGrowthAudit(limit: number = 20, days: number = 30): Promise<SkillGrowthAuditEntry[]> {
  const response = await apiRequest<SkillGrowthAuditApiResponse>(`/skill-growth/audit?limit=${limit}&days=${days}`);
  return response.items.map(mapAuditEntry);
}

export async function getSkillGrowthAuditStats(timeRangeDays: number): Promise<SkillGrowthAuditStats> {
  const response = await apiRequest<SkillGrowthAuditStatsApiResponse>(
    `/skill-growth/audit/stats?time_range_days=${timeRangeDays}`,
  );
  return {
    totalEvents: response.total_events,
    avgConfidence: response.avg_confidence,
    byStatus: response.by_status.map((item) => ({
      key: item.key,
      count: item.count,
      percentage: item.percentage,
    })),
    topSkills: response.top_skills.map((item) => ({
      skillName: item.skill_name,
      skillId: item.skill_id,
      count: item.count,
      percentage: item.percentage,
    })),
    timeRangeDays: response.time_range_days,
  };
}
