/**
 * [INPUT] store/config/providerTypes::BuiltInProviderId (POS: 内置 LLM Provider ID 枚举)
 * [OUTPUT] BUILT_IN_PROVIDER_ICON_LOADERS: 内置 Provider 品牌 SVG 按需加载映射
 * [POS] model-service 层本地 Provider 品牌 SVG 加载器（源自 @lobehub/icons-static-svg v1.102.0，MIT）；每个 Provider 独立 dynamic import chunk，零 peer 依赖。
 */

import type { BuiltInProviderId } from '@/store/config/providerCatalog';

export type ProviderBrandIconModule = { default: string };

export type ProviderBrandIconLoader = () => Promise<ProviderBrandIconModule>;

/** LobeHub static SVG slug (without `.svg`) — SSOT for filesystem existence tests. */
export const BUILT_IN_PROVIDER_SVG_SLUGS: Record<BuiltInProviderId, string> = {
  openai: 'openai',
  anthropic: 'anthropic',
  gemini: 'gemini-color',
  deepseek: 'deepseek-color',
  openrouter: 'openrouter-color',
  zai: 'zai',
  xai: 'xai',
  ollama: 'ollama',
  moonshot: 'moonshot',
  lm_studio: 'lmstudio',
  groq: 'groq',
  dashscope: 'qwen-color',
  minimax: 'minimax-color',
  mistral: 'mistral-color',
  together_ai: 'together-color',
  siliconflow: 'siliconcloud-color',
  volcengine: 'doubao-color',
  fireworks_ai: 'fireworks-color',
  azure: 'azure-color',
  spark: 'spark-color',
  perplexity: 'perplexity-color',
  jina_ai: 'jina',
  bedrock: 'bedrock-color',
  xiaomi_mimo: 'xiaomimimo',
  nvidia: 'nvidia-color',
  ai302: 'ai302-color',
  opencode_go: 'opencode',
  vercel_ai_gateway: 'vercel',
};

/**
 * Explicit per-provider dynamic imports — required for Vite code splitting.
 * Do not replace with template literals.
 */
export const BUILT_IN_PROVIDER_ICON_LOADERS: Record<BuiltInProviderId, ProviderBrandIconLoader> = {
  openai: () => import('./icons/openai.svg'),
  anthropic: () => import('./icons/anthropic.svg'),
  gemini: () => import('./icons/gemini-color.svg'),
  deepseek: () => import('./icons/deepseek-color.svg'),
  openrouter: () => import('./icons/openrouter-color.svg'),
  zai: () => import('./icons/zai.svg'),
  xai: () => import('./icons/xai.svg'),
  ollama: () => import('./icons/ollama.svg'),
  moonshot: () => import('./icons/moonshot.svg'),
  lm_studio: () => import('./icons/lmstudio.svg'),
  groq: () => import('./icons/groq.svg'),
  dashscope: () => import('./icons/qwen-color.svg'),
  minimax: () => import('./icons/minimax-color.svg'),
  mistral: () => import('./icons/mistral-color.svg'),
  together_ai: () => import('./icons/together-color.svg'),
  siliconflow: () => import('./icons/siliconcloud-color.svg'),
  volcengine: () => import('./icons/doubao-color.svg'),
  fireworks_ai: () => import('./icons/fireworks-color.svg'),
  azure: () => import('./icons/azure-color.svg'),
  spark: () => import('./icons/spark-color.svg'),
  perplexity: () => import('./icons/perplexity-color.svg'),
  jina_ai: () => import('./icons/jina.svg'),
  bedrock: () => import('./icons/bedrock-color.svg'),
  xiaomi_mimo: () => import('./icons/xiaomimimo.svg'),
  nvidia: () => import('./icons/nvidia-color.svg'),
  ai302: () => import('./icons/ai302-color.svg'),
  opencode_go: () => import('./icons/opencode.svg'),
  vercel_ai_gateway: () => import('./icons/vercel.svg'),
};

const iconUrlCache = new Map<BuiltInProviderId, string>();
const iconLoadPromises = new Map<BuiltInProviderId, Promise<string | null>>();

export function getCachedProviderBrandIconUrl(providerId: BuiltInProviderId): string | undefined {
  return iconUrlCache.get(providerId);
}

export async function loadProviderBrandIconUrl(providerId: BuiltInProviderId): Promise<string | null> {
  const cached = iconUrlCache.get(providerId);
  if (cached) {
    return cached;
  }

  const inFlight = iconLoadPromises.get(providerId);
  if (inFlight) {
    return inFlight;
  }

  const promise = BUILT_IN_PROVIDER_ICON_LOADERS[providerId]()
    .then((mod) => {
      const url = mod.default;
      iconUrlCache.set(providerId, url);
      return url;
    })
    .catch(() => null)
    .finally(() => {
      iconLoadPromises.delete(providerId);
    });

  iconLoadPromises.set(providerId, promise);
  return promise;
}

/** Test-only: reset module-level caches between cases. */
export function resetProviderBrandIconCacheForTests(): void {
  iconUrlCache.clear();
  iconLoadPromises.clear();
}
