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
