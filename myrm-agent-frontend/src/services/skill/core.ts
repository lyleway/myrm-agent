/**
 * 技能基础 API：列表/详情/文件、用户配置、启停、环境变量、本机技能路径。
 *
 * [INPUT]
 * @/lib/api::apiRequest,fetchWithTimeout (POS: frontend API request helper)
 * @/store/skill/types::Skill 等 DTO (POS: 技能 store 类型)
 *
 * [OUTPUT]
 * 技能 CRUD、用户配置、启停、环境变量、本机路径 API 函数与 DTO（含 `ScanFinding`）。
 *
 * [POS]
 * Frontend 技能 API client 的基础分片。`/skills/*` REST 契约；其余分片复用它的 DTO。
 */

import { apiRequest, fetchWithTimeout } from '@/lib/api';
import type {
  Skill,
  SkillListResponse,
  UserSkillConfig,
  UpdateUserSkillConfigRequest,
  SkillSortBy,
  SkillSortOrder,
  LocalSkillPathsResponse,
  LocalSkillPathPreviewResponse,
  LocalSkillPathAdoptResponse,
} from '@/store/skill/types';

const SKILLS_API_PREFIX = '/skills';

export interface ScanFinding {
  threat_type: string;
  severity: number;
  description: string;
  line_number: number | null;
}

export interface ListSkillsParams {
  type?: 'prebuilt' | 'local';
  sortBy?: SkillSortBy;
  order?: SkillSortOrder;
}

/**
 * 获取技能列表
 * @param params 查询参数
 */
export async function listSkills(params: ListSkillsParams = {}): Promise<SkillListResponse> {
  const { type, sortBy = 'name', order = 'asc' } = params;

  const queryParams = new URLSearchParams();
  if (type) {
    queryParams.append('type', type);
  }
  queryParams.append('sort_by', sortBy);
  queryParams.append('order', order);

  const endpoint = `${SKILLS_API_PREFIX}?${queryParams.toString()}`;

  return apiRequest<SkillListResponse>(endpoint);
}

/**
 * 获取技能详情
 * @param skillId 技能 ID
 */
export async function getSkill(skillId: string): Promise<Skill> {
  return apiRequest<Skill>(`${SKILLS_API_PREFIX}/${skillId}`);
}

export interface SkillAgentUsage {
  skill_id: string;
  agent_count: number;
  agents: Array<{ id: string; name: string }>;
}

export async function getSkillAgentUsage(skillId: string): Promise<SkillAgentUsage> {
  return apiRequest<SkillAgentUsage>(`${SKILLS_API_PREFIX}/${skillId}/agent-usage`);
}

/**
 * 在系统文件管理器中打开本地技能目录
 * @param skillId 技能 ID
 */
export async function revealSkill(skillId: string): Promise<{ status: string; path: string }> {
  return apiRequest<{ status: string; path: string }>(`${SKILLS_API_PREFIX}/${skillId}/reveal`, {
    method: 'POST',
  });
}

/**
 * 获取技能文件内容（如 SKILL.md）
 * @param skillId 技能 ID
 * @param filename 文件名
 */
export async function getSkillFile(skillId: string, filename: string): Promise<string> {
  const response = await fetchWithTimeout(`${SKILLS_API_PREFIX}/${skillId}/files/${filename}`);

  if (!response.ok) {
    throw new Error(`Failed to fetch skill file: ${response.statusText}`);
  }

  return response.text();
}

export interface UpdateSkillFileResponse {
  status: string;
  skill_id: string;
  filename: string;
  is_clean: boolean;
  trust_recommendation: string;
  findings_count: number;
  content_hash?: string | null;
  version_persisted?: boolean;
  version_number?: number | null;
}

/**
 * 保存技能文件内容并自动触发安全审计
 * @param skillId 技能 ID
 * @param filename 文件名
 * @param content 文件正文
 */
export async function saveSkillFile(
  skillId: string,
  filename: string,
  content: string,
  options?: { ifMatch?: string | null },
): Promise<UpdateSkillFileResponse> {
  const headers: Record<string, string> = {};
  if (options?.ifMatch) {
    headers['If-Match'] = options.ifMatch.startsWith('"') ? options.ifMatch : `"${options.ifMatch}"`;
  }
  return apiRequest<UpdateSkillFileResponse>(`${SKILLS_API_PREFIX}/${skillId}/files/${filename}`, {
    method: 'PUT',
    body: JSON.stringify({ content }),
    headers,
  });
}

/**
 * 获取用户技能配置
 */
export async function getUserSkillConfig(): Promise<UserSkillConfig> {
  return apiRequest<UserSkillConfig>(`${SKILLS_API_PREFIX}/config`);
}

/**
 * 更新用户技能配置
 * @param request 更新请求
 */
export async function updateUserSkillConfig(request: UpdateUserSkillConfigRequest): Promise<UserSkillConfig> {
  return apiRequest<UserSkillConfig>(`${SKILLS_API_PREFIX}/config`, {
    method: 'PUT',
    body: JSON.stringify(request),
  });
}

/**
 * 获取用户可用的技能列表
 */
export async function getUserAvailableSkills(): Promise<SkillListResponse> {
  return apiRequest<SkillListResponse>(`${SKILLS_API_PREFIX}/available`);
}

// ========== Enable/Disable with security scan ==========

export interface EnableSkillResponse {
  skill_id: string;
  enabled: boolean;
  blocked: boolean;
  scan_findings: ScanFinding[];
  pending_approval?: boolean;
  required_permissions?: string[];
}

export async function enableSkill(skillId: string, force: boolean = false): Promise<EnableSkillResponse> {
  const params = force ? '?force=true' : '';
  return apiRequest<EnableSkillResponse>(`${SKILLS_API_PREFIX}/${skillId}/enable${params}`, { method: 'POST' });
}

export async function disableSkill(skillId: string): Promise<EnableSkillResponse> {
  return apiRequest<EnableSkillResponse>(`${SKILLS_API_PREFIX}/${skillId}/disable`, { method: 'POST' });
}

// ========== Skill env var management ==========

export interface SkillEnvVarsResponse {
  skill_id: string;
  env_vars: Record<string, string>;
  required_env: string[];
  primary_env: string | null;
}

export async function getSkillEnvVars(skillId: string): Promise<SkillEnvVarsResponse> {
  return apiRequest<SkillEnvVarsResponse>(`${SKILLS_API_PREFIX}/${skillId}/env`);
}

export async function updateSkillEnvVars(
  skillId: string,
  envVars: Record<string, string>,
): Promise<SkillEnvVarsResponse> {
  return apiRequest<SkillEnvVarsResponse>(`${SKILLS_API_PREFIX}/${skillId}/env`, {
    method: 'PUT',
    body: JSON.stringify({ env_vars: envVars }),
  });
}

// ========== 本地技能管理 API ==========

/**
 * 获取用户配置的本地技能路径
 */
export async function getLocalSkillPaths(): Promise<LocalSkillPathsResponse> {
  return apiRequest<LocalSkillPathsResponse>(`${SKILLS_API_PREFIX}/local/paths`);
}

/**
 * 更新用户的本地技能路径配置
 * @param paths 路径列表
 */
export async function updateLocalSkillPaths(paths: string[]): Promise<LocalSkillPathsResponse> {
  return apiRequest<LocalSkillPathsResponse>(`${SKILLS_API_PREFIX}/local/paths`, {
    method: 'PUT',
    body: JSON.stringify({ paths }),
  });
}

/**
 * 预览本地技能路径（Dry-run 探测目录下的技能与冲突）
 * @param path 目标路径
 */
export async function previewLocalSkillPath(path: string): Promise<LocalSkillPathPreviewResponse> {
  return apiRequest<LocalSkillPathPreviewResponse>(`${SKILLS_API_PREFIX}/local/paths/preview`, {
    method: 'POST',
    body: JSON.stringify({ path }),
  });
}

/**
 * 采纳本地技能路径（添加路径并批量启用/采纳所选技能）
 * @param path 目标路径
 * @param selectedSkillIds 选中的技能 ID 列表
 * @param agentId 可选挂载目标 Agent ID
 */
export async function adoptLocalSkillPath(
  path: string,
  selectedSkillIds: string[],
  agentId?: string,
  allowUntrusted?: boolean,
): Promise<LocalSkillPathAdoptResponse> {
  return apiRequest<LocalSkillPathAdoptResponse>(`${SKILLS_API_PREFIX}/local/paths/adopt`, {
    method: 'POST',
    body: JSON.stringify({
      path,
      selected_skill_ids: selectedSkillIds,
      agent_id: agentId || null,
      allow_untrusted: Boolean(allowUntrusted),
    }),
  });
}

/**
 * 扫描本地技能
 */
export async function scanLocalSkills(): Promise<SkillListResponse> {
  return apiRequest<SkillListResponse>(`${SKILLS_API_PREFIX}/local/scan`, {
    method: 'POST',
  });
}

/** 切换本地技能响应 */
export interface ToggleLocalSkillResponse {
  skill_id: string;
  enabled: boolean;
}

/**
 * 切换本地技能的启用状态
 * @param skillId 本地技能 ID
 */
export async function toggleLocalSkill(skillId: string): Promise<ToggleLocalSkillResponse> {
  return apiRequest<ToggleLocalSkillResponse>(`${SKILLS_API_PREFIX}/local/toggle`, {
    method: 'POST',
    body: JSON.stringify({ skill_id: skillId }),
  });
}
