import { apiRequest } from '@/lib/api';

// ── Session Handoff ──────────────────────────────────────────────

export interface HandoffResponse {
  targetChannel: string;
  targetSessionKey: string;
}

export const handoffChat = async (chatId: string, targetChannel: string): Promise<HandoffResponse> => {
  return apiRequest<HandoffResponse>(`/chats/${chatId}/handoff`, {
    method: 'POST',
    body: JSON.stringify({ target_channel: targetChannel }),
    headers: { 'Content-Type': 'application/json' },
  });
};

// ── Fission Topology ─────────────────────────────────────────────

export interface FissionTopologyResponse {
  fission_id: string;
  nodes: import('@/store/chat/types').FissionTopologyNode[];
  total_cost_usd: number;
}

export const getFissionTopology = async (chatId: string): Promise<FissionTopologyResponse | null> => {
  try {
    const raw = await apiRequest<unknown>(`/chats/${chatId}/fission`);
    if (!raw) {
      return null;
    }
    if (typeof raw === 'object' && 'data' in raw) {
      const wrapped = raw as { data?: FissionTopologyResponse | null };
      return wrapped.data ?? null;
    }
    return raw as FissionTopologyResponse;
  } catch (error) {
    console.error('Failed to fetch fission topology:', error);
    return null;
  }
};

// ── Conversation Share ───────────────────────────────────────────

export interface ChatShareResponse {
  token: string;
  share_url: string;
  expires_at: number;
  chat_id: string;
  password_protected: boolean;
}

export interface ChatShareStatusResponse {
  shared: boolean;
  revoked: boolean;
  password_protected: boolean;
  share_url?: string | null;
  expires_at?: number | null;
}

export const getChatShareStatus = async (chatId: string): Promise<ChatShareStatusResponse> => {
  return apiRequest<ChatShareStatusResponse>(`/chats/${chatId}/share`);
};

export const createChatShare = async (
  chatId: string,
  ttlDays: number = 7,
  password?: string,
): Promise<ChatShareResponse> => {
  return apiRequest<ChatShareResponse>(`/chats/${chatId}/share`, {
    method: 'POST',
    body: JSON.stringify({
      ttl_days: ttlDays,
      ...(password ? { password } : {}),
    }),
    headers: { 'Content-Type': 'application/json' },
  });
};

export const revokeChatShare = async (chatId: string): Promise<void> => {
  await apiRequest(`/chats/${chatId}/share`, { method: 'DELETE' });
};

// ── 5-Contract Delivery Status ────────────────────────────────────

export interface PhaseContractRecord {
  phase: string;
  status: 'pending' | 'in_progress' | 'satisfied' | 'violated' | 'waiting_approval';
  summary: string;
  evidence?: string[];
  progress_pct: number;
  details?: Record<string, unknown>;
}

export interface FiveContractSnapshotResponse {
  contracts: Record<string, PhaseContractRecord>;
  current_phase: string;
  overall_progress_pct: number;
  is_fully_satisfied: boolean;
  has_violations: boolean;
}

export const getChatDeliveryContracts = async (chatId: string): Promise<FiveContractSnapshotResponse> => {
  return apiRequest<FiveContractSnapshotResponse>(`/chats/${chatId}/delivery-contracts`);
};
