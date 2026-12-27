/**
 * [INPUT]
 * @/lib/api::ApiError, apiRequest (POS: authenticated backend HTTP client)
 * @/lib/utils/mcp-config::parseMcpFindingsFromApiErrorDetails (POS: MCP scan error parser)
 * @/store/config/types::MCPScanBatchResult, MCPScanResult, MCPServiceConfig, SearchServiceConfig, ValidationResult
 *
 * [OUTPUT]
 * Search provider manifest/validation APIs and MCP scan/verify/options/OAuth APIs.
 *
 * [POS]
 * Search and MCP integration HTTP client helpers split out of `llm-config.ts`.
 */

import { ApiError, apiRequest } from '@/lib/api';
import { parseMcpFindingsFromApiErrorDetails } from '@/lib/utils/mcp-config';
import type {
  MCPScanBatchResult,
  MCPScanResult,
  MCPServiceConfig,
  SearchServiceConfig,
  ValidationResult,
} from '@/store/config/types';

export interface SearchProviderManifestEntry {
  slug: string;
  name: string;
  nameZh: string;
  deploymentScope: string;
  requiresApiKey: boolean;
  requiresApiBase: boolean;
  backendReady: boolean;
  acceptsNewConfig: boolean;
}

export interface SearchProvidersResponse {
  providers: SearchProviderManifestEntry[];
  maxChainSize: number;
}

export const fetchSearchProviders = async (isLocal: boolean): Promise<SearchProvidersResponse> =>
  apiRequest<SearchProvidersResponse>(`/integrations/search/providers?isLocal=${isLocal ? 'true' : 'false'}`);

export const validateSearchServiceConfig = async (config: SearchServiceConfig): Promise<ValidationResult> => {
  const startTime = performance.now();
  try {
    await apiRequest('/integrations/search/verify', {
      method: 'POST',
      body: JSON.stringify(config),
      silent: true,
    });
    return { success: true, latency: Math.round(performance.now() - startTime) };
  } catch (error) {
    const latency = Math.round(performance.now() - startTime);
    if (error instanceof ApiError) {
      return {
        success: false,
        message: error.message,
        latency,
        retriable: error.retriable,
        businessCode: error.businessCode,
      };
    }
    return {
      success: false,
      message: error instanceof Error ? error.message : 'Network request failed',
      latency,
    };
  }
};

export interface MCPToolDetail {
  name: string;
  description: string;
  readOnlyHint: boolean;
  destructiveHint: boolean;
  idempotentHint: boolean;
  openWorldHint: boolean;
}

interface MCPVerifyData {
  tools_count: number;
  service_name: string;
  instructions: string | null;
  tools: MCPToolDetail[];
  config_scan?: MCPScanResult;
  runtime_scan?: MCPScanResult;
}

export const scanMCPConfig = async (config: MCPServiceConfig): Promise<MCPScanResult> =>
  apiRequest<MCPScanResult>('/integrations/mcp/scan', {
    method: 'POST',
    body: JSON.stringify(config),
  });

export const scanMCPConfigBatch = async (configs: MCPServiceConfig[]): Promise<MCPScanBatchResult> =>
  apiRequest<MCPScanBatchResult>('/integrations/mcp/scan-batch', {
    method: 'POST',
    body: JSON.stringify({ configs }),
  });

export const validateMCPConfig = async (
  config: MCPServiceConfig,
  acknowledgedHighRisks = false,
): Promise<ValidationResult> => {
  const startTime = performance.now();
  try {
    const query = acknowledgedHighRisks ? '?acknowledgedHighRisks=true' : '';
    const data = await apiRequest<MCPVerifyData>(`/integrations/mcp/verify${query}`, {
      method: 'POST',
      body: JSON.stringify(config),
    });
    return {
      success: true,
      latency: Math.round(performance.now() - startTime),
      instructions: data.instructions ?? undefined,
    };
  } catch (error) {
    const latency = Math.round(performance.now() - startTime);
    if (error instanceof ApiError) {
      return {
        success: false,
        message: error.message,
        latency,
        scanFindings: parseMcpFindingsFromApiErrorDetails(error.details),
        retriable: error.retriable,
        businessCode: error.businessCode,
      };
    }
    return {
      success: false,
      message: error instanceof Error ? error.message : 'Network request failed',
      latency,
    };
  }
};

export interface FetchMCPToolsResult {
  tools: MCPToolDetail[];
  error: boolean;
}

export const fetchMCPTools = async (config: MCPServiceConfig): Promise<FetchMCPToolsResult> => {
  try {
    const data = await apiRequest<MCPVerifyData>('/integrations/mcp/verify', {
      method: 'POST',
      body: JSON.stringify(config),
    });
    return { tools: data.tools ?? [], error: false };
  } catch {
    return { tools: [], error: true };
  }
};

export interface MCPOptionsResponse {
  allowStdio: boolean;
  allowSse: boolean;
  allowedTypes: string[];
  requireHttps?: boolean;
  ssrfProtectionEnabled?: boolean;
  verifyTimeout?: number;
}

export const getMCPOptions = async (): Promise<MCPOptionsResponse> => {
  try {
    return await apiRequest<MCPOptionsResponse>('/integrations/mcp/options', {
      method: 'GET',
      silent: true,
    });
  } catch (error) {
    console.error('Failed to fetch MCP options:', error);
    return {
      allowStdio: true,
      allowSse: true,
      allowedTypes: ['sse', 'stdio', 'streamable_http'],
    };
  }
};

export interface MCPOAuthStartResponse {
  authorization_url: string;
  state: string;
}

export type MCPOAuthStatusMap = Record<string, { connected: boolean; reauth_required: boolean; scope: string | null }>;

export const startMCPOAuth = async (params: {
  server_name: string;
  server_url: string;
  authorization_endpoint: string;
  token_endpoint: string;
  client_id: string;
  client_secret?: string;
  scope?: string;
  redirect_uri: string;
}): Promise<MCPOAuthStartResponse> =>
  apiRequest<MCPOAuthStartResponse>('/integrations/mcp/oauth/start', {
    method: 'POST',
    body: JSON.stringify(params),
  });

export const checkMCPOAuthStateStatus = async (state: string): Promise<{ status: string }> =>
  apiRequest<{ status: string }>(`/integrations/mcp/oauth/status/${encodeURIComponent(state)}`, {
    silent: true,
  });

export const getMCPOAuthStatus = async (): Promise<MCPOAuthStatusMap> =>
  apiRequest<MCPOAuthStatusMap>('/integrations/mcp/oauth/status', { method: 'GET' });

export const disconnectMCPOAuth = async (serverName: string): Promise<void> => {
  await apiRequest(`/integrations/mcp/oauth/${encodeURIComponent(serverName)}`, { method: 'DELETE' });
};
