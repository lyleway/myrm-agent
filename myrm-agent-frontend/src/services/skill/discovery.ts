/**
 * 技能发现 API：搜索、预览、安装、更新、卸载、URL 安装、信任与进化锁、自定义源、技能池同步。
 *
 * [INPUT]
 * @/lib/api::apiRequest (POS: frontend API request helper)
 * ./core::ScanFinding (POS: 扫描发现 DTO)
 *
 * [OUTPUT]
 * Discovery DTO 与 `/skills/discovery/*` 搜索/预览/安装/更新/卸载/自定义源/技能池 API，信任与进化锁 API。
 *
 * [POS]
 * Frontend 技能发现 client。远程操作（预览/安装/更新）使用长于默认值的请求超时。
 */

import { apiRequest } from '@/lib/api';
import type { ScanFinding } from './core';

const SKILLS_API_PREFIX = '/skills';

/** Remote skill operations (preview/analyze/install) download from GitHub or
 * archives; the default 30s request timeout would abort mid-operation on slow
 * networks even though the server eventually succeeds. Keep the client request
 * open well beyond the server-side zip download cap (30s) and git clone cap (60s). */
const SKILL_REMOTE_OP_TIMEOUT_MS = 120_000;

// ========== Skill Discovery API ==========

export interface DiscoverySearchResult {
  id: string;
  name: string;
  description: string;
  source: string;
  author: string;
  install_url: string;
  install_method: string;
  version: string;
  stars: number;
  downloads: number;
  tags: string[];
  readme_url: string | null;
  subdirectory: string | null;
  /** SPDX identifier the publisher states; empty or absent when the source does not say. */
  license?: string;
  /** Null when the package is not installed in the local scope. */
  installed_version: string | null;
  upgrade_available: boolean;
  /** Null when the package is not linked to a locally installed skill. */
  installed_skill_id?: string | null;
  package_type?: 'skill' | 'agent_plugin' | string;
  keywords?: string[];
  declared_mcp_servers?: string[];
}

export interface DiscoverySearchResponse {
  results: DiscoverySearchResult[];
  total: number;
  query: string;
}

export interface DiscoveryInstallResponse {
  success: boolean;
  skill_name: string;
  skill_id: string;
  installed_path: string;
  version?: string;
  error: string;
  /** Machine-readable error code (archive_security.* etc.) aligned with server
   * SkillInstallResponse; empty when the failure is not security-classified. */
  error_code?: string;
  mounted?: boolean;
  mount_agent_id?: string;
  mount_skill_id?: string;
  mount_already_present?: boolean;
  mount_error?: string;
  allowlist_appended?: boolean;
  allowlist_append_error?: string;
  installed_skills?: string[];
  declared_mcp_servers?: string[];
  /** Set when a market replace captured a pre-update snapshot for rollback. */
  pre_replace_batch_id?: string | null;
  snapshot_truncated?: boolean;
}

export interface DiscoveryInstallOptions {
  agentId?: string;
  mountToAgent?: boolean;
}

export interface DiscoveryPreviewResponse {
  skill_id: string;
  name: string;
  description: string;
  version: string;
  files: string[];
  scan_findings: ScanFinding[];
  is_clean: boolean;
  package_type?: 'skill' | 'agent_plugin' | string;
  installed_skills?: string[];
  declared_mcp_servers?: string[];
}

export async function searchDiscoverySkills(
  query: string,
  limit: number = 30,
  userId?: string,
  packageType: 'all' | 'skill' | 'agent_plugin' = 'all',
): Promise<DiscoverySearchResponse> {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  if (userId) {
    params.set('user_id', userId);
  }
  if (packageType && packageType !== 'all') {
    params.set('package_type', packageType);
  }
  return apiRequest<DiscoverySearchResponse>(`${SKILLS_API_PREFIX}/discovery/search?${params}`);
}

export async function previewDiscoverySkill(skillId: string, source: string): Promise<DiscoveryPreviewResponse> {
  return apiRequest<DiscoveryPreviewResponse>(`${SKILLS_API_PREFIX}/discovery/preview`, {
    method: 'POST',
    timeout: SKILL_REMOTE_OP_TIMEOUT_MS,
    body: JSON.stringify({ skill_id: skillId, source }),
  });
}

export async function installDiscoverySkill(
  skillId: string,
  source: string,
  options?: DiscoveryInstallOptions,
): Promise<DiscoveryInstallResponse> {
  return apiRequest<DiscoveryInstallResponse>(`${SKILLS_API_PREFIX}/discovery/install`, {
    method: 'POST',
    timeout: SKILL_REMOTE_OP_TIMEOUT_MS,
    body: JSON.stringify({
      skill_id: skillId,
      source,
      agent_id: options?.agentId,
      mount_to_agent: options?.mountToAgent ?? true,
    }),
  });
}

export async function updateDiscoverySkill(
  skillName: string,
  skillId: string,
  source: string,
): Promise<DiscoveryInstallResponse> {
  return apiRequest<DiscoveryInstallResponse>(`${SKILLS_API_PREFIX}/discovery/update`, {
    method: 'POST',
    timeout: SKILL_REMOTE_OP_TIMEOUT_MS,
    body: JSON.stringify({
      skill_name: skillName,
      skill_id: skillId,
      source,
    }),
  });
}

export async function uninstallDiscoverySkill(
  skillId: string,
  force: boolean = false,
): Promise<DiscoveryInstallResponse> {
  return apiRequest<DiscoveryInstallResponse>(`${SKILLS_API_PREFIX}/discovery/uninstall`, {
    method: 'POST',
    body: JSON.stringify({ skill_id: skillId, force }),
  });
}

export interface SkillUrlInfo {
  url: string;
  name: string;
  description: string;
  is_installed: boolean;
}

export interface DiscoveryAnalyzeUrlResponse {
  urls: SkillUrlInfo[];
}

export async function analyzeDiscoveryUrl(url: string): Promise<DiscoveryAnalyzeUrlResponse> {
  return apiRequest<DiscoveryAnalyzeUrlResponse>(`${SKILLS_API_PREFIX}/discovery/analyze-url`, {
    method: 'POST',
    timeout: SKILL_REMOTE_OP_TIMEOUT_MS,
    body: JSON.stringify({ url }),
  });
}

export async function installDiscoverySkillFromUrl(
  url: string,
  options?: DiscoveryInstallOptions,
): Promise<DiscoveryInstallResponse> {
  return apiRequest<DiscoveryInstallResponse>(`${SKILLS_API_PREFIX}/discovery/install-from-url`, {
    method: 'POST',
    timeout: SKILL_REMOTE_OP_TIMEOUT_MS,
    body: JSON.stringify({
      url,
      agent_id: options?.agentId,
      mount_to_agent: options?.mountToAgent ?? true,
    }),
  });
}

export async function trustSkill(skillId: string): Promise<{ skill_id: string; trust: string }> {
  return apiRequest(`${SKILLS_API_PREFIX}/${skillId}/trust`, {
    method: 'POST',
  });
}

export async function untrustSkill(skillId: string): Promise<{ skill_id: string; trust: string }> {
  return apiRequest(`${SKILLS_API_PREFIX}/${skillId}/trust`, {
    method: 'DELETE',
  });
}

export async function toggleEvolutionLock(
  skillId: string,
  locked: boolean,
): Promise<{ skill_id: string; evolution_locked: boolean }> {
  return apiRequest(`${SKILLS_API_PREFIX}/${skillId}/evolution-lock?locked=${locked}`, { method: 'POST' });
}

// --- Custom Skill Sources ---

export interface CustomSource {
  url: string;
  source_type: string;
  label: string;
  healthy: boolean;
}

export interface CustomSourceListResponse {
  sources: CustomSource[];
}

export interface CustomSourceProbeResponse {
  reachable: boolean;
  skill_count: number;
  url: string;
}

export async function getCustomSources(): Promise<CustomSourceListResponse> {
  return apiRequest<CustomSourceListResponse>(`${SKILLS_API_PREFIX}/discovery/sources`);
}

export async function addCustomSource(
  url: string,
  sourceType: string = 'well-known',
  label: string = '',
): Promise<CustomSourceProbeResponse> {
  return apiRequest<CustomSourceProbeResponse>(`${SKILLS_API_PREFIX}/discovery/sources`, {
    method: 'POST',
    body: JSON.stringify({ url, source_type: sourceType, label }),
  });
}

export async function removeCustomSource(url: string): Promise<{ removed: boolean }> {
  return apiRequest<{ removed: boolean }>(`${SKILLS_API_PREFIX}/discovery/sources?url=${encodeURIComponent(url)}`, {
    method: 'DELETE',
  });
}

// --- Skill Pool Cross-Agent Sync ---

export interface SkillPoolSyncResponse {
  success: boolean;
  skill_id: string;
  synced_agents: string[];
  failed_agents: string[];
}

export async function syncSkillPoolToAgents(skillId: string, targetAgentIds: string[]): Promise<SkillPoolSyncResponse> {
  return apiRequest<SkillPoolSyncResponse>(`${SKILLS_API_PREFIX}/discovery/pool/sync`, {
    method: 'POST',
    body: JSON.stringify({
      skill_id: skillId,
      target_agent_ids: targetAgentIds,
    }),
  });
}
