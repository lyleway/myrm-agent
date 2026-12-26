/**
 * [INPUT]
 * (pure types and static provider/domain lookup tables)
 *
 * [OUTPUT]
 * ModelsDevCost / ModelsDevLimit / ModelsDevModalities / ModelsDevModel / ModelsDevProvider / ModelsDevApiResponse
 * APP_TO_MODELS_DEV_PROVIDER_MAP / getProviderIdFromUrl / findProviderByApiUrl / hasModelsDevSupport / getEffectiveProviderId
 *
 * [POS]
 * Type definitions and provider/URL mapping helpers for `models-dev.ts`.
 */

export interface ModelsDevCost {
  input: number;
  output: number;
  cache_read?: number;
  cache_write?: number;
}

export interface ModelsDevLimit {
  context?: number;
  output?: number;
}

export interface ModelsDevModalities {
  input?: string[];
  output?: string[];
}

export interface ModelsDevModel {
  id: string;
  name: string;
  family?: string;
  attachment?: boolean;
  reasoning?: boolean;
  tool_call?: boolean;
  temperature?: boolean;
  knowledge?: string;
  release_date?: string;
  last_updated?: string;
  modalities?: ModelsDevModalities | string[];
  open_weights?: boolean;
  cost?: ModelsDevCost;
  limit?: ModelsDevLimit;
  status?: 'deprecated' | string;
  interleaved?: boolean;
}

export interface ModelsDevProvider {
  id: string;
  env?: string[];
  npm?: string;
  api?: string;
  name: string;
  doc?: string;
  models: Record<string, ModelsDevModel>;
}

export type ModelsDevApiResponse = Record<string, ModelsDevProvider>;

const MODELS_DEV_TO_APP_PROVIDER_MAP: Record<string, string> = {
  openai: 'openai',
  anthropic: 'anthropic',
  google: 'gemini',
  deepseek: 'deepseek',
  openrouter: 'openrouter',
  xai: 'xai',
  groq: 'groq',
  'moonshotai-cn': 'moonshot',
  'alibaba-cn': 'dashscope',
  zai: 'zai',
  'minimax-coding-plan': 'minimax',
  together: 'together_ai',
  fireworks: 'fireworks_ai',
  jina: 'jina_ai',
  nvidia: 'nvidia',
  '302ai': 'ai302',
  'opencode-go': 'opencode_go',
  vercel: 'vercel_ai_gateway',
};

const CUSTOM_TYPE_TO_MODELS_DEV_MAP: Record<string, string> = {
  openai: 'openai',
  gemini: 'google',
  anthropic: 'anthropic',
};

const URL_DOMAIN_TO_PROVIDER_MAP: Record<string, string> = {
  'api.openai.com': 'openai',
  'api.anthropic.com': 'anthropic',
  'generativelanguage.googleapis.com': 'google',
  'api.deepseek.com': 'deepseek',
  'open.bigmodel.cn': 'zai',
  'api.moonshot.cn': 'moonshotai-cn',
  'dashscope.aliyuncs.com': 'alibaba-cn',
  'dashscope-intl.aliyuncs.com': 'alibaba',
  'coding.dashscope.aliyuncs.com': 'alibaba-coding-plan-cn',
  'coding-intl.dashscope.aliyuncs.com': 'alibaba-coding-plan',
  'api.groq.com': 'groq',
  'api.x.ai': 'xai',
  'openrouter.ai': 'openrouter',
  'api.mistral.ai': 'mistral',
  'api.cohere.ai': 'cohere',
  'api.cohere.com': 'cohere',
  'api.perplexity.ai': 'perplexity',
  'api.together.xyz': 'together',
  'api.fireworks.ai': 'fireworks',
  'api.minimax.io': 'minimax-coding-plan',
  'api.minimaxi.com': 'minimax-coding-plan',
  'integrate.api.nvidia.com': 'nvidia',
  'api.302.ai': '302ai',
  'opencode.ai': 'opencode-go',
  'ai-gateway.vercel.sh': 'vercel',
};

export const APP_TO_MODELS_DEV_PROVIDER_MAP: Record<string, string> = Object.entries(
  MODELS_DEV_TO_APP_PROVIDER_MAP,
).reduce(
  (acc, [modelsDevId, appId]) => {
    acc[appId] = modelsDevId;
    return acc;
  },
  {} as Record<string, string>,
);

export function getProviderIdFromUrl(apiUrl: string): string | null {
  if (!apiUrl) {
    return null;
  }
  try {
    const hostname = new URL(apiUrl).hostname.toLowerCase();
    return hostname in URL_DOMAIN_TO_PROVIDER_MAP ? URL_DOMAIN_TO_PROVIDER_MAP[hostname] : null;
  } catch {
    return null;
  }
}

export function findProviderByApiUrl(data: ModelsDevApiResponse, apiUrl: string): string | null {
  if (!apiUrl) {
    return null;
  }
  let inputHostname: string;
  try {
    inputHostname = new URL(apiUrl).hostname.toLowerCase();
  } catch {
    return null;
  }

  let bestMatch: string | null = null;
  let bestModelCount = -1;

  for (const [providerId, provider] of Object.entries(data)) {
    if (!provider.api) {
      continue;
    }
    try {
      const providerHostname = new URL(provider.api).hostname.toLowerCase();
      if (providerHostname === inputHostname) {
        const modelCount = Object.keys(provider.models).length;
        if (modelCount > bestModelCount) {
          bestModelCount = modelCount;
          bestMatch = providerId;
        }
      }
    } catch {
      continue;
    }
  }
  return bestMatch;
}

export function hasModelsDevSupport(
  appProviderId: string,
  options?: { providerType?: string; apiUrl?: string },
): boolean {
  if (appProviderId in APP_TO_MODELS_DEV_PROVIDER_MAP) {
    return true;
  }
  if (options?.apiUrl && getProviderIdFromUrl(options.apiUrl)) {
    return true;
  }
  if (options?.providerType && options.providerType in CUSTOM_TYPE_TO_MODELS_DEV_MAP) {
    return true;
  }
  return false;
}

export function getEffectiveProviderId(
  appProviderId: string,
  options?: { providerType?: string; apiUrl?: string },
): string {
  if (appProviderId in APP_TO_MODELS_DEV_PROVIDER_MAP) {
    return appProviderId;
  }
  if (options?.apiUrl) {
    const urlProviderId = getProviderIdFromUrl(options.apiUrl);
    if (urlProviderId) {
      return urlProviderId;
    }
  }
  if (options?.providerType && options.providerType in CUSTOM_TYPE_TO_MODELS_DEV_MAP) {
    return CUSTOM_TYPE_TO_MODELS_DEV_MAP[options.providerType];
  }
  return appProviderId;
}
