import { describe, expect, it } from 'vitest';

import type { MCPRegistryInput, MCPRegistryInstallOption, MCPRegistryServer } from '@/services/mcpRegistry';

import {
  buildMcpConfigFromRegistry,
  registryConfigName,
  registryRequiredSecretKeys,
  registrySecretKey,
} from '../mcpRegistryConfig';

const server = (overrides: Partial<MCPRegistryServer> = {}): MCPRegistryServer => ({
  qualifiedName: 'io.acme/weather',
  displayName: 'Acme Weather',
  description: 'Forecasts for any city',
  version: '1.2.3',
  iconUrl: null,
  homepage: null,
  installOptions: [],
  ...overrides,
});

const input = (overrides: Partial<MCPRegistryInput>): MCPRegistryInput => ({
  target: 'header',
  name: 'X-Region',
  description: '',
  required: false,
  secret: false,
  default: null,
  choices: [],
  ...overrides,
});

const remote = (overrides: Partial<MCPRegistryInstallOption> = {}): MCPRegistryInstallOption => ({
  transport: 'streamable_http',
  url: 'https://mcp.acme.dev/mcp',
  command: null,
  args: [],
  env: {},
  headers: {},
  inputs: [],
  ...overrides,
});

const local = (overrides: Partial<MCPRegistryInstallOption> = {}): MCPRegistryInstallOption => ({
  transport: 'stdio',
  url: null,
  command: 'npx',
  args: ['-y', '@acme/weather@1.2.3'],
  env: {},
  headers: {},
  inputs: [],
  ...overrides,
});

describe('buildMcpConfigFromRegistry: 托管端点', () => {
  it('没有任何输入时只写端点，并记下它来自注册中心的哪个条目', () => {
    const config = buildMcpConfigFromRegistry({ server: server(), option: remote(), values: {} }, 'acme-weather');

    expect(config).toEqual({
      name: 'acme-weather',
      type: 'streamable_http',
      url: 'https://mcp.acme.dev/mcp',
      description: 'Forecasts for any city',
      enabled: true,
      extra_params: { registryQualifiedName: 'io.acme/weather' },
    });
  });

  it('sse 端点保留自己的传输方式', () => {
    const config = buildMcpConfigFromRegistry(
      { server: server(), option: remote({ transport: 'sse' }), values: {} },
      'x',
    );

    expect(config.type).toBe('sse');
  });

  it('发布者写死的请求头原样带上，用户填的普通请求头写成值，凭据写成密钥引用', () => {
    const option = remote({
      headers: { 'X-Api-Version': '2024-01-01' },
      inputs: [
        input({ name: 'X-Region', default: 'eu' }),
        input({ name: 'Authorization', secret: true, required: true }),
        input({ name: 'X-Optional', required: false }),
      ],
    });

    const config = buildMcpConfigFromRegistry(
      { server: server(), option, values: { 'X-Region': ' us ', 'X-Optional': '  ' } },
      'acme',
    );

    expect(config.headers).toEqual({
      'X-Api-Version': '2024-01-01',
      'X-Region': 'us',
      Authorization: '{{secret:IO_ACME_WEATHER_AUTHORIZATION}}',
    });
  });

  it('必填的凭据没到位时服务器保持禁用，可选的凭据不影响启用', () => {
    const required = remote({ inputs: [input({ name: 'Authorization', secret: true, required: true })] });
    const optional = remote({ inputs: [input({ name: 'Authorization', secret: true, required: false })] });

    expect(buildMcpConfigFromRegistry({ server: server(), option: required, values: {} }, 'a').enabled).toBe(false);
    expect(buildMcpConfigFromRegistry({ server: server(), option: optional, values: {} }, 'a').enabled).toBe(true);
  });

  it('凭据的值不会进入配置，即使调用方把它放进了 values', () => {
    const option = remote({ inputs: [input({ name: 'Authorization', secret: true, required: true })] });

    const config = buildMcpConfigFromRegistry(
      { server: server(), option, values: { Authorization: 'Bearer leaked-value' } },
      'a',
    );

    expect(JSON.stringify(config)).not.toContain('leaked-value');
  });

  it.each(['constructor', 'toString', 'hasOwnProperty'])(
    '注册中心给的输入名「%s」与对象自带成员同名时，没填就是没填，填了才有值',
    (name) => {
      const option = remote({ inputs: [input({ name })] });

      const unanswered = buildMcpConfigFromRegistry({ server: server(), option, values: {} }, 'a');
      const answered = buildMcpConfigFromRegistry({ server: server(), option, values: { [name]: 'v' } }, 'a');

      expect(unanswered.headers).toBeUndefined();
      expect(answered.headers).toEqual({ [name]: 'v' });
    },
  );

  it('没有描述时用显示名当描述', () => {
    const config = buildMcpConfigFromRegistry(
      { server: server({ description: '' }), option: remote(), values: {} },
      'a',
    );

    expect(config.description).toBe('Acme Weather');
  });
});

describe('buildMcpConfigFromRegistry: 本地包', () => {
  it('写出启动命令与固定版本的参数，并复制参数数组而不是共用它', () => {
    const option = local();

    const config = buildMcpConfigFromRegistry({ server: server(), option, values: {} }, 'acme');

    expect(config).toMatchObject({ type: 'stdio', command: 'npx', args: ['-y', '@acme/weather@1.2.3'], enabled: true });
    expect(config.url).toBeUndefined();
    expect(config.headers).toBeUndefined();
    expect(config.args).not.toBe(option.args);
  });

  it('环境变量放在 extra_params.env：发布者写死的、用户填的；凭据只在 required_secrets 里按变量名声明', () => {
    const option = local({
      env: { ACME_MODE: 'readonly' },
      inputs: [
        input({ target: 'env', name: 'ACME_REGION', required: true }),
        input({ target: 'env', name: 'ACME_API_KEY', secret: true, required: true }),
        input({ target: 'env', name: 'ACME_TEAM_TOKEN', secret: true, required: false }),
      ],
    });

    const config = buildMcpConfigFromRegistry({ server: server(), option, values: { ACME_REGION: 'eu' } }, 'acme');

    expect(config.extra_params).toEqual({
      registryQualifiedName: 'io.acme/weather',
      env: { ACME_MODE: 'readonly', ACME_REGION: 'eu' },
    });
    expect(config.required_secrets).toEqual(['ACME_API_KEY', 'ACME_TEAM_TOKEN']);
    expect(config.enabled).toBe(false);
  });

  it('没有环境变量时不写空的 env', () => {
    const config = buildMcpConfigFromRegistry({ server: server(), option: local(), values: {} }, 'acme');

    expect(config.extra_params).toEqual({ registryQualifiedName: 'io.acme/weather' });
    expect(config.required_secrets).toBeUndefined();
  });
});

describe('registrySecretKey', () => {
  it('本地服务器的环境变量凭据沿用变量名：运行时按同名注入', () => {
    expect(registrySecretKey(server(), input({ target: 'env', name: 'ACME_API_KEY', secret: true }))).toBe(
      'ACME_API_KEY',
    );
  });

  it('请求头凭据的键带上服务器标识，两个服务器的 Authorization 不会共用一个密钥', () => {
    const header = input({ name: 'Authorization', secret: true });

    expect(registrySecretKey(server(), header)).toBe('IO_ACME_WEATHER_AUTHORIZATION');
    expect(registrySecretKey(server({ qualifiedName: 'io.acme/maps' }), header)).toBe('IO_ACME_MAPS_AUTHORIZATION');
    expect(registrySecretKey(server(), input({ name: 'X-Api-Key', secret: true }))).toBe('IO_ACME_WEATHER_X_API_KEY');
  });
});

describe('registryRequiredSecretKeys', () => {
  it('只列出缺了就不能用的凭据', () => {
    const option = remote({
      inputs: [
        input({ name: 'Authorization', secret: true, required: true }),
        input({ name: 'X-Team', secret: true, required: false }),
        input({ name: 'X-Region', required: true }),
      ],
    });

    expect(registryRequiredSecretKeys(server(), option)).toEqual(['IO_ACME_WEATHER_AUTHORIZATION']);
  });
});

describe('registryConfigName', () => {
  it.each([
    { displayName: 'Acme Weather', qualifiedName: 'io.acme/weather', expected: 'acme-weather' },
    { displayName: '  --Acme!!  ', qualifiedName: 'io.acme/weather', expected: 'acme' },
    { displayName: '天气', qualifiedName: 'io.acme/weather-tool', expected: 'weather-tool' },
    { displayName: '天气', qualifiedName: '天气/天气', expected: 'mcp-server' },
    { displayName: 'a'.repeat(49) + ' b', qualifiedName: 'io.acme/x', expected: 'a'.repeat(49) },
  ])('$displayName → $expected', ({ displayName, qualifiedName, expected }) => {
    expect(registryConfigName(server({ displayName, qualifiedName }))).toBe(expected);
  });
});
