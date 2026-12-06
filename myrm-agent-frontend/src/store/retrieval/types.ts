import type { MemoryReindexResult } from '@/services/memory/reindex';

export type ApplyStatus = 'idle' | 'applying' | 'success' | 'error';

export interface ProviderModelConfig {
  provider: string;
  model: string;
  apiKey: string;
  apiBase?: string;
}

export interface RetrievalConfig {
  // Embedding 配置（临时编辑状态）
  embeddingConfig: ProviderModelConfig;
  embeddingApplied: boolean;
  embeddingAppliedAt?: number;
  embeddingApplyStatus: ApplyStatus;
  embeddingApplyMessage?: string;

  // Orphan collection 状态（模型切换后的旧记忆检测）
  orphanCount: number;

  // 旧记忆迁移运行状态：'running' 期间轮询服务端后台任务，'done' 带逐条计数，'error' 表示运行中断
  reindexStatus: ReindexRunStatus;
  reindexProgress: { done: number; total: number };
  reindexResult: MemoryReindexResult | null;
}

export type ReindexRunStatus = 'idle' | 'running' | 'done' | 'error';

interface RetrievalActions {
  // 初始化
  initRetrieval: () => Promise<void>;

  // Embedding 配置
  setEmbeddingConfig: (config: ProviderModelConfig) => void;
  applyEmbedding: () => Promise<{ success: boolean; message: string }>;
  resetEmbeddingToApplied: () => void;

  // Orphan 重建
  checkOrphanCollections: () => Promise<void>;
  executeReindex: () => Promise<void>;
  dismissOrphanWarning: () => void;

  // 重置所有配置
  reset: () => void;
}

export type RetrievalStore = RetrievalConfig & RetrievalActions & { isInitialized: boolean };
