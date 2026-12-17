/**
 * 桌面工作流技能录制 API：录制会话、事件上报、意图计划分析/编译、发布。
 *
 * [INPUT]
 * @/lib/api::apiRequest (POS: frontend API request helper)
 *
 * [OUTPUT]
 * Workflow plan DTO 与 `/skills/desktop-recorder/*` 开始/停止/会话/事件/分析/编译/发布 API 函数。
 *
 * [POS]
 * Frontend 桌面录制 client，由 WorkflowRecorderModal 消费。
 */

import { apiRequest } from '@/lib/api';

const SKILLS_API_PREFIX = '/skills';

// --- Desktop Workflow Skill Recorder ---

export interface WorkflowPlanStep {
  step_id: string;
  title: string;
  description: string;
  tool_hint?: string;
  target_app?: string;
  variables_used?: string[];
}

export interface WorkflowIntentPlan {
  name: string;
  description?: string;
  intent?: string;
  steps: WorkflowPlanStep[];
  variables?: Record<string, string>;
  allowed_tools?: string[];
}

export interface AnalyzeDesktopPlanResponse {
  plan: WorkflowIntentPlan;
  event_count: number;
  validation_errors: string[];
}

export interface CompileDesktopPlanResponse {
  markdown_content: string;
  validation_errors: string[];
}

export interface PublishDesktopSkillResponse {
  skill_id: string;
  skill_name: string;
  status: string;
  file_path: string;
}

export async function startDesktopRecording(
  sessionId: string,
  appScope: string = 'all',
): Promise<{
  session_id: string;
  status: string;
  started_at: number;
  /** False when the platform cannot capture (no desktop, or screen access not granted yet). */
  capture_active: boolean;
  capture_error: string | null;
}> {
  return apiRequest(`${SKILLS_API_PREFIX}/desktop-recorder/start`, {
    method: 'POST',
    body: JSON.stringify({ session_id: sessionId, app_scope: appScope }),
  });
}

export async function stopDesktopRecording(
  sessionId: string,
): Promise<{ session_id: string; status: string; event_count: number; duration_seconds: number }> {
  return apiRequest(`${SKILLS_API_PREFIX}/desktop-recorder/stop`, {
    method: 'POST',
    body: JSON.stringify({ session_id: sessionId }),
  });
}

export interface DesktopRecordingSessionState {
  session_id: string;
  status: string;
  events_count: number;
  /** How many older events were evicted at the session cap; non-zero means a clipped trace. */
  events_dropped: number;
  /** False when the platform stopped capturing (unsupported, missing permission, failure). */
  capture_active: boolean;
  capture_error: string | null;
}

/** Poll the live recording session: interaction count plus whether capture is still running. */
export async function getDesktopRecordingSession(sessionId: string): Promise<DesktopRecordingSessionState> {
  return apiRequest(`${SKILLS_API_PREFIX}/desktop-recorder/session/${encodeURIComponent(sessionId)}`);
}

export async function recordDesktopEvent(payload: {
  session_id: string;
  seq: number;
  action: string;
  app_name?: string;
  window_title?: string;
  element_title?: string;
  value?: string;
}): Promise<{ status: string; recorded_count: number; events_dropped: number }> {
  return apiRequest(`${SKILLS_API_PREFIX}/desktop-recorder/event`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function analyzeDesktopPlan(
  sessionId: string,
  skillName: string = 'desktop-workflow-skill',
  intentHint: string = '',
): Promise<AnalyzeDesktopPlanResponse> {
  return apiRequest<AnalyzeDesktopPlanResponse>(`${SKILLS_API_PREFIX}/desktop-recorder/analyze-plan`, {
    method: 'POST',
    body: JSON.stringify({ session_id: sessionId, skill_name: skillName, intent_hint: intentHint }),
  });
}

export async function compileDesktopPlan(plan: WorkflowIntentPlan): Promise<CompileDesktopPlanResponse> {
  return apiRequest<CompileDesktopPlanResponse>(`${SKILLS_API_PREFIX}/desktop-recorder/compile-plan`, {
    method: 'POST',
    body: JSON.stringify({ plan }),
  });
}

export async function publishDesktopSkill(
  sessionId: string,
  skillName: string,
  markdownContent: string,
  description: string = '',
  overwrite: boolean = false,
): Promise<PublishDesktopSkillResponse> {
  return apiRequest<PublishDesktopSkillResponse>(`${SKILLS_API_PREFIX}/desktop-recorder/publish`, {
    method: 'POST',
    body: JSON.stringify({
      session_id: sessionId,
      skill_name: skillName,
      markdown_content: markdownContent,
      description,
      overwrite,
    }),
  });
}
