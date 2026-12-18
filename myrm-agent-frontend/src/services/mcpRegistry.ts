/**
 * [INPUT]
 * - lib/api::apiRequest (POS: authenticated REST client)
 *
 * [OUTPUT]
 * - MCPRegistryInput, MCPRegistryInstallOption, MCPRegistryServer, MCPRegistrySearchResult
 * - searchMCPRegistry
 *
 * [POS]
 * Client of `/integrations/mcp/registry/search`: one page of the MCP registry the backend is configured with, each
 * server with the ways Settings can install it. The backend decides what is safe to offer; the types mirror its
 * contract (`app/schemas/mcp_registry.py`).
 */

import { apiRequest } from '@/lib/api';

/** A value the install needs from the user: a plain setting to type in, or a credential to declare. */
export interface MCPRegistryInput {
  /** `env`: an environment variable of a local server; `header`: an HTTP header of a hosted one. */
  target: 'env' | 'header';
  name: string;
  description: string;
  required: boolean;
  /** A credential: its value belongs in the agent's secrets and is never typed or stored here. */
  secret: boolean;
  default: string | null;
  choices: string[];
}

/** One way to run a server: a hosted URL, or a pinned `npx` / `uvx` package. */
export interface MCPRegistryInstallOption {
  transport: 'streamable_http' | 'sse' | 'stdio';
  url: string | null;
  command: string | null;
  args: string[];
  /** Values the publisher fixed. */
  env: Record<string, string>;
  headers: Record<string, string>;
  inputs: MCPRegistryInput[];
}

export interface MCPRegistryServer {
  qualifiedName: string;
  displayName: string;
  description: string;
  version: string;
  iconUrl: string | null;
  homepage: string | null;
  /** Empty when the server cannot be installed in one click; `homepage` is then the way on. */
  installOptions: MCPRegistryInstallOption[];
}

export interface MCPRegistrySearchResult {
  servers: MCPRegistryServer[];
  /** Pass to the next call for the following page; `null` on the last one. */
  nextCursor: string | null;
}

export const searchMCPRegistry = async (
  query: string = '',
  cursor: string | null = null,
): Promise<MCPRegistrySearchResult> => {
  const params = new URLSearchParams();
  if (query) {
    params.set('q', query);
  }
  if (cursor) {
    params.set('cursor', cursor);
  }
  const queryString = params.toString();
  return apiRequest<MCPRegistrySearchResult>(
    `/integrations/mcp/registry/search${queryString ? `?${queryString}` : ''}`,
    { method: 'GET', silent: true },
  );
};
