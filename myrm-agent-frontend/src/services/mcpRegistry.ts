import { apiRequest } from '@/lib/api';

// Official MCP Registry (registry.modelcontextprotocol.io), proxied and cached by the backend.

/** The registry rejects shorter search text; mirrors the backend's `MIN_QUERY_LENGTH`. */
export const MCP_REGISTRY_MIN_QUERY_LENGTH = 3;

export type MCPRegistryTransport = 'stdio' | 'streamable_http' | 'sse';

export interface MCPRegistryServer {
  qualifiedName: string;
  displayName: string;
  description: string;
  iconUrl: string | null;
  homepage: string | null;
  /** False when the server only ships in a form this app cannot run (container image, bundle). */
  installable: boolean;
}

export interface MCPRegistrySearchResult {
  servers: MCPRegistryServer[];
  /** Pass back to fetch the next page; null on the last page. */
  nextCursor: string | null;
}

/** A value the user supplies before installing; `{name}` in the recipe refers to it. */
export interface MCPRegistryInput {
  name: string;
  description: string;
  required: boolean;
  secret: boolean;
  default: string | null;
  choices: string[];
}

/** A server plus how to install it: a launch command (stdio) or an endpoint (`url` / `headers`), with `{name}` placeholders. */
export interface MCPRegistryServerDetail extends MCPRegistryServer {
  transportType: MCPRegistryTransport;
  command: string | null;
  args: string[];
  env: Record<string, string>;
  url: string | null;
  headers: Record<string, string>;
  inputs: MCPRegistryInput[];
}

export const searchMCPRegistry = async (
  query: string = '',
  cursor: string | null = null,
  limit: number = 20,
): Promise<MCPRegistrySearchResult> => {
  const params = new URLSearchParams({ limit: String(limit) });
  if (query) {
    params.set('q', query);
  }
  if (cursor) {
    params.set('cursor', cursor);
  }
  return apiRequest<MCPRegistrySearchResult>(`/integrations/mcp/registry/search?${params}`, {
    method: 'GET',
    silent: true,
  });
};

export const getMCPRegistryDetail = async (qualifiedName: string): Promise<MCPRegistryServerDetail> => {
  const encodedName = qualifiedName
    .split('/')
    .map((segment) => encodeURIComponent(segment))
    .join('/');
  return apiRequest<MCPRegistryServerDetail>(`/integrations/mcp/registry/detail/${encodedName}`, {
    method: 'GET',
    silent: true,
  });
};
