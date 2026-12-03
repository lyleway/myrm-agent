import { apiRequest } from '@/lib/api';

export interface TurnOutlineItem {
  turn_index: number;
  user_message_id: string;
  assistant_message_id: string | null;
  prompt_preview: string;
  reply_preview: string | null;
  created_at: string | null;
  message_count: number;
}

/**
 * 获取轻量会话轮次大纲投影
 */
export const getChatOutline = async (chatId: string): Promise<TurnOutlineItem[]> => {
  return apiRequest(`/chats/${chatId}/outline`);
};

export interface TrajectoryStep {
  step_index: number;
  tool_name: string;
  tool_args: Record<string, unknown>;
  tool_result_summary: string | null;
  is_error: boolean;
  duration_ms: number;
  tokens_used: number;
}

export interface TurnTrajectory {
  turn_id: string;
  user_prompt: string;
  assistant_reply: string | null;
  steps: TrajectoryStep[];
  total_steps: number;
  total_tokens: number;
  created_at: string | null;
}

export interface SessionTrajectoryResponse {
  session_id: string;
  title: string | null;
  turns: TurnTrajectory[];
  total_turns: number;
  total_tool_calls: number;
  total_tokens: number;
}

/**
 * 获取会话完整执行轨迹 (Trajectory)
 */
export const getSessionTrajectory = async (chatId: string): Promise<SessionTrajectoryResponse> => {
  return apiRequest(`/chats/${chatId}/trajectory`);
};

export interface ReplayDeterminismResponse {
  session_id: string;
  determinism_score: number;
  tool_sequence_similarity: number;
  tool_set_jaccard: number;
  args_similarity: number;
  original_tool_count: number;
  replayed_tool_count: number;
  drifted_tools: string[];
  verdict: string;
}

/**
 * 重放会话并计算确定性指标
 */
export const replayChatSession = async (
  chatId: string,
  mode: 'live' | 'mock' = 'live',
): Promise<ReplayDeterminismResponse> => {
  return apiRequest(`/chats/${chatId}/replay`, {
    method: 'POST',
    body: JSON.stringify({ mode }),
  });
};
