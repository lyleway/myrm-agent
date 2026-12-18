import { describe, expect, it } from 'vitest';
import type { MCPRegistryInput, MCPRegistryServerDetail } from '@/services/mcpRegistry';
import {
  buildRegistryMcpConfig,
  initialRegistryValues,
  isSecretRegistryInput,
  missingRegistryInputs,
} from '../registryInstall';

const input = (overrides: Partial<MCPRegistryInput> & Pick<MCPRegistryInput, 'name'>): MCPRegistryInput => ({
  description: '',
  required: false,
  secret: false,
  default: null,
  choices: [],
  ...overrides,
});

const detail = (overrides: Partial<MCPRegistryServerDetail> = {}): MCPRegistryServerDetail => ({
  qualifiedName: 'io.github.acme/git',
  displayName: 'Git Tools',
  description: 'Git tools',
  iconUrl: null,
  homepage: null,
  installable: true,
  transportType: 'stdio',
  command: 'npx',
  args: ['-y', '@acme/git@1.2.3'],
  env: {},
  url: null,
  headers: {},
  inputs: [],
  ...overrides,
});

describe('buildRegistryMcpConfig (stdio)', () => {
  it('launches the recipe command and keeps the environment where the runtime reads it', () => {
    const config = buildRegistryMcpConfig(
      detail({
        env: { API_KEY: '{API_KEY}', MODE: 'stdio' },
        inputs: [input({ name: 'API_KEY', required: true, secret: true })],
      }),
      { API_KEY: '  sk-123  ' },
    );

    expect(config).toMatchObject({
      type: 'stdio',
      command: 'npx',
      args: ['-y', '@acme/git@1.2.3'],
      url: null,
      headers: null,
      enabled: true,
      description: 'Git tools',
    });
    // The runtime and the static scanner read env from extra_params.env; surrounding whitespace is not part of a secret.
    expect(config.extra_params).toEqual({
      env: { API_KEY: 'sk-123', MODE: 'stdio' },
      registryQualifiedName: 'io.github.acme/git',
    });
  });

  it('substitutes placeholders inside arguments', () => {
    const config = buildRegistryMcpConfig(
      detail({
        args: ['-y', '@acme/git@1.2.3', '--out', '{out}', '--db={db}'],
        inputs: [input({ name: 'out' }), input({ name: 'db' })],
      }),
      { out: '/tmp/out', db: 'postgres' },
    );

    expect(config.args).toEqual(['-y', '@acme/git@1.2.3', '--out', '/tmp/out', '--db=postgres']);
  });

  it('drops an optional environment variable the user left blank instead of exporting it empty', () => {
    const config = buildRegistryMcpConfig(
      detail({
        env: { REGION: '{REGION}', TOKEN: '{TOKEN}' },
        inputs: [input({ name: 'REGION' }), input({ name: 'TOKEN' })],
      }),
      { REGION: '   ', TOKEN: 'abc' },
    );

    expect(config.extra_params).toEqual({ env: { TOKEN: 'abc' }, registryQualifiedName: 'io.github.acme/git' });
  });

  it('omits extra_params.env entirely when no variable survives', () => {
    const config = buildRegistryMcpConfig(
      detail({ env: { REGION: '{REGION}' }, inputs: [input({ name: 'REGION' })] }),
      {
        REGION: '',
      },
    );

    expect(config.extra_params).toEqual({ registryQualifiedName: 'io.github.acme/git' });
  });

  it('keeps `$` sequences in a typed secret literal', () => {
    const secret = "pa$$word$&$1$'$`";
    const config = buildRegistryMcpConfig(
      detail({ env: { TOKEN: 'Bearer {TOKEN}' }, inputs: [input({ name: 'TOKEN' })] }),
      {
        TOKEN: secret,
      },
    );

    expect((config.extra_params as { env: Record<string, string> }).env.TOKEN).toBe(`Bearer ${secret}`);
  });

  it('leaves text in braces that is not an input of the recipe alone', () => {
    const config = buildRegistryMcpConfig(detail({ args: ['--format', '{"a":1}', '{unknown}'] }), {});

    expect(config.args).toEqual(['--format', '{"a":1}', '{unknown}']);
  });
});

describe('buildRegistryMcpConfig (remote)', () => {
  const remote = (overrides: Partial<MCPRegistryServerDetail> = {}) =>
    detail({
      transportType: 'streamable_http',
      command: null,
      args: [],
      url: 'https://{region}.acme.dev/mcp',
      headers: { Authorization: 'Bearer {api_key}' },
      inputs: [input({ name: 'region', required: true }), input({ name: 'api_key', secret: true })],
      ...overrides,
    });

  it('fills the endpoint and headers', () => {
    const config = buildRegistryMcpConfig(remote(), { region: 'eu', api_key: 'k-1' });

    expect(config).toMatchObject({
      type: 'streamable_http',
      url: 'https://eu.acme.dev/mcp',
      command: null,
      args: null,
      headers: { Authorization: 'Bearer k-1' },
    });
    expect(config.extra_params).toEqual({ registryQualifiedName: 'io.github.acme/git' });
  });

  it('sends no header at all when its credential is left blank', () => {
    const config = buildRegistryMcpConfig(remote(), { region: 'eu', api_key: '' });

    expect(config.headers).toBeNull();
  });

  it('keeps the sse transport', () => {
    expect(buildRegistryMcpConfig(remote({ transportType: 'sse' }), { region: 'eu', api_key: '' }).type).toBe('sse');
  });
});

describe('placeholder names come from the registry', () => {
  it.each(['constructor', '__proto__', 'toString', 'hasOwnProperty'])(
    'treats `%s` as an ordinary input name',
    (name) => {
      const recipe = detail({ env: { VALUE: `{${name}}` }, inputs: [input({ name, required: true })] });
      const values = initialRegistryValues(recipe.inputs);

      expect(missingRegistryInputs(recipe.inputs, values).map((i) => i.name)).toEqual([name]);
      expect(buildRegistryMcpConfig(recipe, values).extra_params).toEqual({
        registryQualifiedName: 'io.github.acme/git',
      });

      const filled = Object.fromEntries([[name, 'typed']]);
      expect(missingRegistryInputs(recipe.inputs, filled)).toEqual([]);
      expect((buildRegistryMcpConfig(recipe, filled).extra_params as { env: Record<string, string> }).env.VALUE).toBe(
        'typed',
      );
    },
  );

  it('a placeholder that names an inherited member but no input is left as text', () => {
    expect(buildRegistryMcpConfig(detail({ args: ['{constructor}'] }), {}).args).toEqual(['{constructor}']);
  });
});

describe('config name', () => {
  it.each([
    ['ai.autorfp/mcp', 'autorfp-mcp'],
    ['io.github.acme/git', 'acme-git'],
    ['io.github.acme/acme-git', 'acme-git'],
    ['ai.clize/clize', 'clize'],
    ['com.Acme.Corp/My.Server_v2', 'corp-my-server_v2'],
    ['com.acme/-', 'acme--'],
  ])('%s becomes %s', (qualifiedName, expected) => {
    expect(buildRegistryMcpConfig(detail({ qualifiedName }), {}).name).toBe(expected);
  });

  it('is capped so the tool-name prefix still fits', () => {
    const name = buildRegistryMcpConfig(detail({ qualifiedName: `ai.acme/${'x'.repeat(120)}` }), {}).name;

    expect(name.length).toBeLessThanOrEqual(50);
  });

  it('falls back to a fixed name when nothing usable is left', () => {
    expect(buildRegistryMcpConfig(detail({ qualifiedName: '../.' }), {}).name).toBe('mcp-server');
  });
});

describe('wizard helpers', () => {
  it('prefills registry defaults', () => {
    expect(initialRegistryValues([input({ name: 'A', default: 'eu' }), input({ name: 'B' })])).toEqual({
      A: 'eu',
      B: '',
    });
  });

  it('reports required inputs that are blank or whitespace', () => {
    const inputs = [input({ name: 'A', required: true }), input({ name: 'B', required: true }), input({ name: 'C' })];

    expect(missingRegistryInputs(inputs, { A: ' ', B: 'x', C: '' }).map((i) => i.name)).toEqual(['A']);
  });

  it.each([
    [{ name: 'region', secret: true }, true],
    [{ name: 'API_KEY', secret: false }, true],
    [{ name: 'Authorization', secret: false }, true],
    [{ name: 'region', secret: false }, false],
  ])('masks %j: %s', (field, expected) => {
    expect(isSecretRegistryInput(field)).toBe(expected);
  });
});
