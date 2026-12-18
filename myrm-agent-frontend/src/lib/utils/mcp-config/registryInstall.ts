import type { MCPRegistryInput, MCPRegistryServerDetail } from '@/services/mcpRegistry';
import type { MCPServiceConfig } from '@/store/config/types';
import { parseServerConfig } from './mcpConfigParser';

// Same grammar as the backend's install-plan builder: ASCII only, with '-' and '.' because
// input names double as environment-variable and header names.
const PLACEHOLDER = /\{([A-Za-z0-9_.-]+)\}/g;

// Names that suggest a credential: masked even when the registry forgot to flag the input secret.
const SENSITIVE_NAME = /key|secret|token|password|credential|auth/i;

type Values = Readonly<Record<string, string>>;

/** The trimmed value typed for `name`; undefined when `name` is not an input of the recipe. */
function valueOf(values: Values, name: string): string | undefined {
  // Names come from the registry: an own-property check keeps `constructor` and friends from resolving to inherited members.
  return Object.hasOwn(values, name) ? values[name].trim() : undefined;
}

/** Fills `{name}` placeholders; `blank` is set when one of them refers to an input left empty. */
function fill(template: string, values: Values): { text: string; blank: boolean } {
  let blank = false;
  // A replacer function, not a replacement string: '$&' or '$1' in a typed secret must stay literal.
  const text = template.replace(PLACEHOLDER, (placeholder, name: string) => {
    const value = valueOf(values, name);
    if (value === undefined) {
      return placeholder;
    }
    if (value === '') {
      blank = true;
    }
    return value;
  });
  return { text, blank };
}

/** Environment variables or headers: an entry that needs a value the user left blank is dropped, not sent empty. */
function fillEntries(entries: Readonly<Record<string, string>>, values: Values): Record<string, string> {
  const filled: Record<string, string> = {};
  for (const [name, template] of Object.entries(entries)) {
    const { text, blank } = fill(template, values);
    if (!blank) {
      filled[name] = text;
    }
  }
  return filled;
}

/** `<publisher>-<name>` from the registry's `reverse.dns/name`; the publisher is left out when the name already carries it. */
function registryConfigName(qualifiedName: string): string {
  const [namespace = '', name = ''] = qualifiedName.split('/');
  const publisher = namespace.split('.').pop() ?? '';
  const slug = (name.toLowerCase().includes(publisher.toLowerCase()) ? name : `${publisher}-${name}`)
    .replace(/[^a-zA-Z0-9_-]/g, '-')
    .toLowerCase()
    .slice(0, 50);
  return /[a-z0-9]/.test(slug) ? slug : 'mcp-server';
}

/** Whether the wizard should mask the field: the registry says it is secret, or its name looks like a credential. */
export function isSecretRegistryInput(input: Pick<MCPRegistryInput, 'name' | 'secret'>): boolean {
  return input.secret || SENSITIVE_NAME.test(input.name);
}

/** One entry per input, prefilled with the registry's default. */
export function initialRegistryValues(inputs: readonly MCPRegistryInput[]): Record<string, string> {
  return Object.fromEntries(inputs.map((input) => [input.name, input.default ?? '']));
}

/** Required inputs the user has not filled in yet. */
export function missingRegistryInputs(inputs: readonly MCPRegistryInput[], values: Values): MCPRegistryInput[] {
  return inputs.filter((input) => input.required && !valueOf(values, input.name));
}

/**
 * The MCP service config a registry install produces: the recipe with the user's values substituted.
 * Goes through `parseServerConfig` so it has the same shape as an imported config
 * (environment variables under `extra_params.env`, headers on the config itself).
 */
export function buildRegistryMcpConfig(detail: MCPRegistryServerDetail, values: Values): MCPServiceConfig {
  const raw: Record<string, unknown> = {
    type: detail.transportType,
    description: detail.description || detail.displayName,
  };
  if (detail.transportType === 'stdio') {
    const env = fillEntries(detail.env, values);
    raw.command = detail.command;
    raw.args = detail.args.map((arg) => fill(arg, values).text);
    if (Object.keys(env).length > 0) {
      raw.env = env;
    }
  } else {
    raw.url = fill(detail.url ?? '', values).text;
    raw.headers = fillEntries(detail.headers, values);
  }

  const config = parseServerConfig(registryConfigName(detail.qualifiedName), raw);
  return { ...config, extra_params: { ...config.extra_params, registryQualifiedName: detail.qualifiedName } };
}
