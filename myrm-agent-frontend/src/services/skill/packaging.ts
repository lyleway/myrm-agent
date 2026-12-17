/**
 * 技能打包 API：导出预览与下载、上传、校验、工作区目录打包。
 *
 * [INPUT]
 * @/lib/api::apiRequest,fetchWithTimeout (POS: frontend API request helper)
 *
 * [OUTPUT]
 * 技能包 DTO、`SkillExportError` 与预览/下载/上传/校验/打包 API 函数。
 *
 * [POS]
 * Frontend 技能包出入口 client。`/skills/*` 打包下载与上传 REST 契约。
 */

import { apiRequest, fetchWithTimeout } from '@/lib/api';

const SKILLS_API_PREFIX = '/skills';

// ========== 技能打包下载/上传 API ==========

/** 技能包信息 */
export interface SkillPackageInfo {
  name: string;
  description: string;
  version: string;
  author: string | null;
  files: string[];
  is_valid: boolean;
  validation_errors: string[];
}

/** 上传技能响应 */
export interface UploadSkillResponse {
  success: boolean;
  skill_id: string | null;
  skill_name: string | null;
  error: string | null;
  restored_eval_cases: number;
}

/** What a redaction finding detected; the review panel renders each kind in the user's language. */
export type SecretKind =
  | 'api_token'
  | 'environment_variable'
  | 'config_secret'
  | 'json_secret_field'
  | 'database_credential'
  | 'url_secret_parameter'
  | 'url_credential'
  | 'cli_secret_flag'
  | 'telegram_bot_token'
  | 'authorization_header'
  | 'private_key'
  | 'absolute_path';

export interface RedactionResponse {
  line_number: number;
  original: string;
  redacted: string;
  kinds: SecretKind[];
}

export interface PackagePreviewResponse {
  success: boolean;
  is_safe: boolean;
  error: string | null;
  redactions: Record<string, RedactionResponse[]> | null;
  eval_cases_count: number;
  /** 预览所基于的文件树摘要；导出时随“忽略脱敏”决定一并回传 */
  review_digest: string;
}

/** 技能在预览之后被修改：忽略脱敏的索引已失效，需重新预览 */
export const SKILL_CHANGED_SINCE_PREVIEW = 'skill_changed_since_preview';

/** 技能导出失败（携带后端机器可读错误码） */
export class SkillExportError extends Error {
  constructor(
    message: string,
    readonly code?: string,
  ) {
    super(message);
    this.name = 'SkillExportError';
  }
}

/**
 * 预览技能打包结果，检查是否有敏感信息
 * @param skillId 技能 ID
 */
export async function previewSkillPackage(skillId: string): Promise<PackagePreviewResponse> {
  return apiRequest<PackagePreviewResponse>(`${SKILLS_API_PREFIX}/${skillId}/preview`);
}

/** 解析导出失败响应：后端 detail 为字符串或 {message, error_code} */
async function toSkillExportError(response: Response): Promise<SkillExportError> {
  const raw = await response.text();
  try {
    const detail: unknown = (JSON.parse(raw) as { detail?: unknown }).detail;
    if (typeof detail === 'string') {
      return new SkillExportError(detail);
    }
    if (detail && typeof detail === 'object') {
      const { message, error_code: code } = detail as { message?: string; error_code?: string };
      return new SkillExportError(message ?? raw, code);
    }
  } catch {
    // 非 JSON 响应：回退为原始文本
  }
  return new SkillExportError(raw);
}

/**
 * 下载技能为 ZIP 包
 * @param skillId 技能 ID
 * @param applyRedactions 是否应用脱敏
 * @param ignoredRedactions 忽略脱敏的索引字典 (filename -> indices)
 * @param exportFormat 导出格式
 * @param reviewDigest 预览返回的文件树摘要（携带忽略决定时必须回传）
 * @returns blob 与后端 Content-Disposition 提供的文件名
 */
export async function downloadSkill(
  skillId: string,
  applyRedactions: boolean = false,
  ignoredRedactions: Record<string, number[]> = {},
  exportFormat: 'agent_plugin' | 'raw_skill' = 'agent_plugin',
  reviewDigest?: string,
): Promise<{ blob: Blob; filename: string | null }> {
  const response = await fetchWithTimeout(`${SKILLS_API_PREFIX}/${skillId}/export`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${localStorage.getItem('auth_token') || ''}`,
    },
    body: JSON.stringify({
      apply_redactions: applyRedactions,
      ignored_redactions: ignoredRedactions,
      export_format: exportFormat,
      review_digest: reviewDigest,
    }),
  });

  if (!response.ok) {
    throw await toSkillExportError(response);
  }

  const blob = await response.blob();
  const disposition = response.headers.get('Content-Disposition') || '';
  const filenameMatch = disposition.match(/filename="?([^";]+)"?/);
  return { blob, filename: filenameMatch ? filenameMatch[1] : null };
}

/**
 * 上传技能 ZIP 包并注册
 * @param file ZIP 文件
 * @param force 是否强制覆盖同名技能
 */
export async function uploadSkill(file: File, force: boolean = false): Promise<UploadSkillResponse> {
  const formData = new FormData();
  formData.append('file', file);

  return apiRequest<UploadSkillResponse>(`${SKILLS_API_PREFIX}/upload?force=${force}`, {
    method: 'POST',
    body: formData,
  });
}

/**
 * 验证技能 ZIP 包（不注册）
 * @param file ZIP 文件
 */
export async function validateSkillZip(file: File): Promise<SkillPackageInfo> {
  const formData = new FormData();
  formData.append('file', file);

  return apiRequest<SkillPackageInfo>(`${SKILLS_API_PREFIX}/validate`, {
    method: 'POST',
    body: formData,
  });
}

/**
 * 打包工作空间目录为 ZIP
 * @param chatId 会话 ID
 * @param directory 要打包的目录路径
 * @param containerId 容器 ID（Docker 模式）
 */
export async function packageWorkspaceDirectory(
  chatId: string,
  directory: string = '',
  containerId?: string,
): Promise<Blob> {
  const formData = new FormData();
  formData.append('chat_id', chatId);
  formData.append('directory', directory);
  if (containerId) {
    formData.append('container_id', containerId);
  }

  const response = await fetchWithTimeout('/storage/workspace/package', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${localStorage.getItem('auth_token') || ''}`,
    },
    body: formData,
  });

  if (!response.ok) {
    const error = await response.text();
    throw new Error(`打包失败: ${error}`);
  }

  return response.blob();
}
