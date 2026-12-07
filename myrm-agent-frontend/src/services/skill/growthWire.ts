/**
 * [OUTPUT]
 * `/skill-growth/*` 与 `/evolution/*` 的状态与来源枚举、证据 DTO、REST 响应形状（线上 `snake_case` 契约）。
 *
 * [POS]
 * growth 客户端的线上契约层；`growth.ts` 把它映射为 `camelCase` 视图模型并对外再导出公共类型。
 */

export type SkillGrowthStatus =
  'PENDING_REVIEW' | 'AUTO_APPLIED' | 'FAILED_SCAN' | 'BLOCKED_LOCKED' | 'APPROVED' | 'REJECTED' | 'APPLY_FAILED';

export type SkillGrowthSource = 'draft' | 'evolution';

export interface RuntimeFailureEvidence {
  source: string;
  tool_name: string;
  error_signature: string;
  tool_args_hash: string | null;
  loop_kind: string | null;
  skill_version: string | null;
  attribution_confidence: number;
  failure_count: number;
  first_seen_at: string;
  last_seen_at: string;
  candidate_skill_names: string[];
}

export interface VerificationProofDto {
  is_verified: boolean;
  hollow_detected: boolean;
  blast_radius?: { files: number; lines: number };
  verification_summary?: string;
  command_results?: Array<{ command?: string; success?: boolean; stdout?: string; stderr?: string }>;
  verified_at?: string;
}

export interface SecurityScanFindingDetailDto {
  threat_type: string;
  severity: string;
  description: string;
  line_number?: number | null;
}

export interface SecurityScanSummaryDto {
  score: number;
  trust_recommendation: 'trusted' | 'installed' | 'untrusted' | 'reject' | string;
  finding_counts?: Record<string, number>;
  total_findings?: number;
  findings?: SecurityScanFindingDetailDto[];
}

export interface SkillGrowthCaseSummaryApiItem {
  id: string;
  source: SkillGrowthSource;
  status: SkillGrowthStatus;
  skill_name: string;
  skill_id: string | null;
  growth_type: string;
  title: string;
  summary: string;
  description: string | null;
  confidence: number | null;
  apply_status: string | null;
  apply_error: string | null;
  reason_code: string | null;
  remediation: string | null;
  runtime_failure: RuntimeFailureEvidence | null;
  chat_id: string | null;
  has_diff: boolean;
  has_trajectory: boolean;
  has_trigger_condition: boolean;
  has_skill_steps: boolean;
  created_at: string;
  impacted_dependents: string[];
  verification_proof?: VerificationProofDto | null;
  target_layer?: string | null;
  target_pathology?: string | null;
  security_scan_summary?: SecurityScanSummaryDto | null;
}

export interface SkillGrowthCaseDetailApiItem extends SkillGrowthCaseSummaryApiItem {
  trigger_condition: string | null;
  skill_steps: string | null;
  original_content: string | null;
  proposed_content: string | null;
  trajectory: string | null;
}

export interface SkillGrowthCaseApiResponse {
  items: SkillGrowthCaseSummaryApiItem[];
  total: number;
}

export interface SkillGrowthStatsApiResponse {
  total: number;
  pending_review: number;
  auto_applied: number;
  blocked: number;
}

export interface SkillGrowthAuditApiItem {
  event_id: string;
  case_id: string;
  source: SkillGrowthSource;
  status: SkillGrowthStatus;
  skill_name: string;
  skill_id: string | null;
  growth_type: string;
  reason: string;
  confidence: number | null;
  severity: string | null;
  reason_code: string | null;
  remediation: string | null;
  created_at: string;
}

export interface SkillGrowthAuditApiResponse {
  items: SkillGrowthAuditApiItem[];
  total: number;
}

export interface SkillGrowthAuditBucketApiItem {
  key: string;
  count: number;
  percentage: number;
}

export interface SkillGrowthAuditSkillBucketApiItem {
  skill_name: string;
  skill_id: string | null;
  count: number;
  percentage: number;
}

export interface SkillGrowthAuditStatsApiResponse {
  total_events: number;
  avg_confidence: number;
  by_status: SkillGrowthAuditBucketApiItem[];
  top_skills: SkillGrowthAuditSkillBucketApiItem[];
  time_range_days: number;
}
