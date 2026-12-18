/**
 * [INPUT]
 * - services/mcpRegistry (POS: registry DTOs; types only)
 * - store/config/types::MCPServiceConfig
 *
 * [OUTPUT]
 * - McpRegistryInstallRequest
 * - registryConfigName, registrySecretKey, registryRequiredSecretKeys, buildMcpConfigFromRegistry
 *
 * [POS]
 * Pure conversion of a registry install option plus the user's answers into the MCP config Settings stores. A credential
 * never becomes a value here: a hosted server's header gets a `{{secret:KEY}}` reference and a local server's env var is
 * declared in `required_secrets`, so the value lives in the agent's vault and the static scan has nothing to block.
 */

import type { MCPRegistryInput, MCPRegistryInstallOption, MCPRegistryServer } from '@/services/mcpRegistry';
import type { MCPServiceConfig } from '@/store/config/types';

export interface McpRegistryInstallRequest {
  server: MCPRegistryServer;
  option: MCPRegistryInstallOption;
  /** What the user entered for each non-secret input, by input name. */
  values: Record<string, string>;
}

const MAX_NAME_LENGTH = 50;
const FALLBACK_NAME = 'mcp-server';

function slug(text: string): string {
  return text
    .replace(/[^a-zA-Z0-9_-]+/g, '-')
    .toLowerCase()
    .slice(0, MAX_NAME_LENGTH)
    .replace(/^-+|-+$/g, '');
}

/** The name a registry server gets in the config list, before a clash with an existing server is resolved. */
export function registryConfigName(server: MCPRegistryServer): string {
  return slug(server.displayName) || slug(server.qualifiedName.split('/').pop() ?? '') || FALLBACK_NAME;
}

/**
 * The vault key a secret input is kept under. A local server receives its secrets as environment variables of the same
 * name, so an env input keeps its own name. A header's key is chosen here and made specific to the server: two servers'
 * `Authorization` headers must not share one secret.
 */
export function registrySecretKey(server: MCPRegistryServer, input: MCPRegistryInput): string {
  if (input.target === 'env') {
    return input.name;
  }
  return `${server.qualifiedName}_${input.name}`.replace(/[^a-zA-Z0-9]+/g, '_').toUpperCase();
}

function requiredSecretInputs(option: MCPRegistryInstallOption): MCPRegistryInput[] {
  return option.inputs.filter((input) => input.secret && input.required);
}

/** The secrets the server cannot work without; installing it without them leaves it disabled. */
export function registryRequiredSecretKeys(server: MCPRegistryServer, option: MCPRegistryInstallOption): string[] {
  return requiredSecretInputs(option).map((input) => registrySecretKey(server, input));
}

export function buildMcpConfigFromRegistry(request: McpRegistryInstallRequest, name: string): MCPServiceConfig {
  const { server, option, values } = request;
  const headers: Record<string, string> = { ...option.headers };
  const env: Record<string, string> = { ...option.env };
  const requiredSecrets: string[] = [];

  for (const input of option.inputs) {
    if (input.secret) {
      const key = registrySecretKey(server, input);
      if (input.target === 'header') {
        headers[input.name] = `{{secret:${key}}}`;
      } else {
        requiredSecrets.push(key);
      }
      continue;
    }
    // Input names come from an untrusted registry: `constructor` or `toString` must read as "not answered", not as an
    // inherited member of `values`.
    const value = (Object.hasOwn(values, input.name) ? values[input.name] : '').trim();
    if (value) {
      (input.target === 'header' ? headers : env)[input.name] = value;
    }
  }

  const config: MCPServiceConfig = {
    name,
    type: option.transport,
    description: server.description || server.displayName,
    // Without its required secrets the server would only fail to connect; the user enables it once they are in place.
    enabled: requiredSecretInputs(option).length === 0,
    extra_params: { registryQualifiedName: server.qualifiedName, ...(Object.keys(env).length > 0 ? { env } : {}) },
  };
  if (option.transport === 'stdio') {
    config.command = option.command;
    config.args = [...option.args];
  } else {
    config.url = option.url;
  }
  if (Object.keys(headers).length > 0) {
    config.headers = headers;
  }
  if (requiredSecrets.length > 0) {
    config.required_secrets = requiredSecrets;
  }
  return config;
}
