/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: 前端统一请求入口)
 *
 * [OUTPUT]
 * - 类型：PipelineQuestion / PipelineQuestionGroup / PipelineRole / PipelineTaskSeed / PipelineTemplate /
 *   PipelineTaskGraphVariant / PipelineTemplateDetail / PipelineInstantiateResult / PipelineEstimateResult
 * - 请求：listPipelines / getPipelineDetail / estimatePipeline / instantiatePipeline
 *
 * [POS]
 * 流水线模板的列表、详情、预估与实例化请求。
 */

import { apiRequest } from '@/lib/api';

export interface PipelineQuestion {
  id: string;
  type: string;
  label: string;
  options: string[];
}

export interface PipelineQuestionGroup {
  group: string;
  group_label: string;
  questions: PipelineQuestion[];
}

export interface PipelineRole {
  role_id: string;
  description: string;
  required_skills: string[];
}

export interface PipelineTaskSeed {
  title_template: string;
  description_template: string;
  role: string;
  parents: number[];
}

export interface PipelineTemplate {
  skill_id: string;
  name: string;
  description: string;
  category: string;
  tags: string[];
  task_count: number;
  roles: string[];
}

export interface PipelineTaskGraphVariant {
  id: string;
  label: string;
  description: string;
  seeds: PipelineTaskSeed[];
}

export interface PipelineTemplateDetail {
  skill_id: string;
  name: string;
  description: string;
  category: string;
  tags: string[];
  discovery_questions: PipelineQuestionGroup[];
  role_templates: PipelineRole[];
  task_graph_seed: PipelineTaskSeed[];
  task_graph_variants?: PipelineTaskGraphVariant[];
}

export interface PipelineInstantiateResult {
  task_ids: string[];
  edges: string[][];
  role_agent_mapping: Record<string, string | null>;
}

export interface PipelineEstimateResult {
  task_count: number;
  skill_count: number;
  estimated_prompt_tokens: number;
  estimated_completion_tokens: number;
  min_estimated_wu: number;
  max_estimated_wu: number;
  base_estimated_wu: number;
  recommended_tier: string;
  tier_mismatch_warning: boolean;
  is_fan_out: boolean;
  fan_out_factor: number;
}

export async function listPipelines(): Promise<{ items: PipelineTemplate[]; total: number }> {
  return apiRequest('/kanban/pipelines');
}

export async function getPipelineDetail(skillId: string): Promise<PipelineTemplateDetail> {
  return apiRequest(`/kanban/pipelines/${skillId}`);
}

export async function estimatePipeline(
  boardId: string,
  data: { skill_id: string; answers: Record<string, string>; variant_id?: string },
): Promise<PipelineEstimateResult> {
  return apiRequest(`/kanban/boards/${boardId}/pipeline/estimate`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export async function instantiatePipeline(
  boardId: string,
  data: { skill_id: string; answers: Record<string, string>; variant_id?: string },
): Promise<PipelineInstantiateResult> {
  return apiRequest(`/kanban/boards/${boardId}/pipeline/instantiate`, {
    method: 'POST',
    body: JSON.stringify(data),
  });
}
