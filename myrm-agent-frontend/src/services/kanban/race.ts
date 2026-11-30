/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: 前端统一请求入口)
 * - ./types::TaskStatus (POS: 看板服务的领域类型层)
 *
 * [OUTPUT]
 * - 类型：RaceLaneSpec / RaceEstimate / RaceLane / RaceFileChange / RaceLaneChanges / RaceLaneFile
 * - 请求：raceEstimate / raceStart / raceLanes / raceDecide / raceLaneChanges / raceLaneFile
 *
 * [POS]
 * 赛马的请求：同一张任务并行跑多条 lane，比较各 lane 的改动后选出胜者。
 */

import { apiRequest } from '@/lib/api';
import type { TaskStatus } from './types';

export interface RaceLaneSpec {
  agent_id?: string | null;
  model_override?: string | null;
  external_agent?: string | null;
  instruction_variant?: string;
  title_suffix?: string;
}

export interface RaceEstimate {
  lanes: number;
  per_lane_avg_tokens: number;
  total_tokens: number;
  based_on_completed_tasks: number;
}

export interface RaceLane {
  task_id: string;
  title: string;
  status: TaskStatus;
  agent_id?: string | null;
  external_agent?: string | null;
  branch?: string | null;
  result: string;
  total_tokens: number;
}

export async function raceEstimate(boardId: string, taskId: string, lanes: number): Promise<RaceEstimate> {
  return apiRequest(`/kanban/boards/${boardId}/tasks/${taskId}/race/estimate?lanes=${lanes}`);
}

export async function raceStart(
  boardId: string,
  taskId: string,
  body: { lanes: RaceLaneSpec[]; branch?: string | null; confirm_cost: boolean },
): Promise<{ parent_task_id: string; lane_ids: string[]; estimate: RaceEstimate }> {
  return apiRequest(`/kanban/boards/${boardId}/tasks/${taskId}/race`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export async function raceLanes(
  boardId: string,
  taskId: string,
): Promise<{ parent_task_id: string; lanes: RaceLane[] }> {
  return apiRequest(`/kanban/boards/${boardId}/tasks/${taskId}/race`);
}

export async function raceDecide(
  boardId: string,
  taskId: string,
  body: { winner_task_id: string; approver?: string | null },
): Promise<{ parent_task_id: string; winner_task_id: string; archived_lane_ids: string[] }> {
  return apiRequest(`/kanban/boards/${boardId}/tasks/${taskId}/race/decide`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export interface RaceFileChange {
  path: string;
  additions: number;
  deletions: number;
}

export interface RaceLaneChanges {
  lane_task_id: string;
  target_branch: string;
  lane_branch: string;
  truncated: boolean;
  files: RaceFileChange[];
}

export interface RaceLaneFile {
  lane_task_id: string;
  path: string;
  target_content: string;
  lane_content: string;
  truncated: boolean;
}

export async function raceLaneChanges(boardId: string, taskId: string, laneTaskId: string): Promise<RaceLaneChanges> {
  return apiRequest(`/kanban/boards/${boardId}/tasks/${taskId}/race/lanes/${laneTaskId}/changes`);
}

export async function raceLaneFile(
  boardId: string,
  taskId: string,
  laneTaskId: string,
  path: string,
): Promise<RaceLaneFile> {
  const params = new URLSearchParams({ path });
  return apiRequest(`/kanban/boards/${boardId}/tasks/${taskId}/race/lanes/${laneTaskId}/file?${params.toString()}`);
}
