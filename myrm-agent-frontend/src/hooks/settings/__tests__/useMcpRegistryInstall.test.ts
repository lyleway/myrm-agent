/** @vitest-environment jsdom */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { McpRegistryInstallRequest } from '@/lib/utils/mcp-config';
import type { MCPRegistryInput, MCPRegistryInstallOption, MCPRegistryServer } from '@/services/mcpRegistry';
import type { MCPScanResult } from '@/store/config/types';

const mocks = vi.hoisted(() => ({
  toast: vi.fn(),
  gate: vi.fn(),
  addConfig: vi.fn(),
  onInstalled: vi.fn(),
}));

const stableT = Object.assign(
  (key: string, values?: Record<string, string>) => (values ? `${key}:${JSON.stringify(values)}` : key),
  { has: () => false },
);

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/hooks/shared/useToast', () => ({ useToast: () => ({ toast: mocks.toast }) }));
vi.mock('@/hooks/settings/useMcpSecurityGate', () => ({
  gateMcpConfigBatch: mocks.gate,
  buildLastScanSummary: (scan: MCPScanResult) => ({ maxSeverity: scan.maxSeverity }),
}));

import { useMcpRegistryInstall } from '@/hooks/settings/useMcpRegistryInstall';

const scan = (overrides: Partial<MCPScanResult> = {}): MCPScanResult =>
  ({
    allowSave: true,
    requiresAcknowledgement: false,
    maxSeverity: 'none',
    findings: [],
    ...overrides,
  }) as MCPScanResult;

const input = (overrides: Partial<MCPRegistryInput>): MCPRegistryInput => ({
  target: 'header',
  name: 'Authorization',
  description: '',
  required: false,
  secret: false,
  default: null,
  choices: [],
  ...overrides,
});

const option = (inputs: MCPRegistryInput[] = []): MCPRegistryInstallOption => ({
  transport: 'streamable_http',
  url: 'https://mcp.acme.dev/mcp',
  command: null,
  args: [],
  env: {},
  headers: {},
  inputs,
});

const request = (inputs: MCPRegistryInput[] = []): McpRegistryInstallRequest => {
  const chosen = option(inputs);
  const server: MCPRegistryServer = {
    qualifiedName: 'io.acme/docs',
    displayName: 'Docs',
    description: 'Search the docs',
    version: '1.0.0',
    iconUrl: null,
    homepage: null,
    installOptions: [chosen],
  };
  return { server, option: chosen, values: {} };
};

const setup = (existingNames: string[] = []) =>
  renderHook(() =>
    useMcpRegistryInstall({ existingNames, addConfig: mocks.addConfig, onInstalled: mocks.onInstalled }),
  );

describe('useMcpRegistryInstall', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset());
    mocks.gate.mockResolvedValue({ blocked: null, needsAcknowledgement: null, scanResults: [scan()] });
  });

  it('扫描通过：添加启用状态的服务器，附上扫描摘要，通知调用方并提示成功', async () => {
    const { result } = setup();

    await act(() => result.current.install(request()));

    expect(mocks.addConfig).toHaveBeenCalledTimes(1);
    expect(mocks.addConfig.mock.calls[0][0]).toMatchObject({
      name: 'docs',
      type: 'streamable_http',
      url: 'https://mcp.acme.dev/mcp',
      enabled: true,
      lastScanSummary: { maxSeverity: 'none' },
    });
    expect(mocks.onInstalled).toHaveBeenCalledTimes(1);
    expect(mocks.toast).toHaveBeenCalledWith(
      expect.objectContaining({ description: `mcpRegistryInstallSuccessDesc:${JSON.stringify({ name: 'docs' })}` }),
    );
  });

  it('名字与已有服务器撞了就编号', async () => {
    const { result } = setup(['docs']);

    await act(() => result.current.install(request()));

    expect(mocks.addConfig.mock.calls[0][0]).toMatchObject({ name: 'docs-2' });
  });

  describe('扫描拒绝', () => {
    const refuse = (findings: MCPScanResult['findings']) =>
      mocks.gate.mockResolvedValue({
        blocked: { name: 'docs' },
        needsAcknowledgement: null,
        scanResults: [scan({ allowSave: false, findings })],
      });

    it('什么都不添加，提示里写明被拒的原因与字段', async () => {
      refuse([
        {
          threatType: 'risky_mcp_profile',
          severity: 'critical',
          description: 'Shell/command MCP grants arbitrary execution',
          field: 'name',
        },
      ]);
      const { result } = setup();

      await act(() => result.current.install(request()));

      expect(mocks.addConfig).not.toHaveBeenCalled();
      expect(mocks.onInstalled).not.toHaveBeenCalled();
      expect(mocks.toast).toHaveBeenCalledWith({
        title: 'mcpScanBlocked',
        description: 'Shell/command MCP grants arbitrary execution (name)',
        variant: 'destructive',
      });
    });

    it('扫描没给出具体发现时退回通用说明', async () => {
      refuse([]);
      const { result } = setup();

      await act(() => result.current.install(request()));

      expect(mocks.toast).toHaveBeenCalledWith(
        expect.objectContaining({ description: 'mcpRegistryInstallBlocked', variant: 'destructive' }),
      );
    });
  });

  describe('扫描发现高风险', () => {
    const highRisk = scan({ requiresAcknowledgement: true, maxSeverity: 'high' });

    beforeEach(() => {
      mocks.gate.mockImplementation(async ([config]) => ({
        blocked: null,
        needsAcknowledgement: { config, scanResult: highRisk },
        scanResults: [highRisk],
      }));
    });

    it('确认之前不添加，只挂起待确认的安装', async () => {
      const { result } = setup();

      await act(() => result.current.install(request()));

      expect(mocks.addConfig).not.toHaveBeenCalled();
      expect(result.current.pendingAck?.config.name).toBe('docs');
      expect(result.current.pendingAck?.scanResult).toBe(highRisk);
    });

    it('确认后才添加，并带上这次扫描的摘要', async () => {
      const { result } = setup();
      await act(() => result.current.install(request()));

      act(() => result.current.confirmAck());

      expect(mocks.addConfig.mock.calls[0][0]).toMatchObject({
        name: 'docs',
        lastScanSummary: { maxSeverity: 'high' },
      });
      expect(result.current.pendingAck).toBeNull();
      expect(mocks.onInstalled).toHaveBeenCalledTimes(1);
    });

    it('取消后什么都没有添加', async () => {
      const { result } = setup();
      await act(() => result.current.install(request()));

      act(() => result.current.cancelAck());

      expect(mocks.addConfig).not.toHaveBeenCalled();
      expect(result.current.pendingAck).toBeNull();
    });
  });

  it('缺少必填凭据：服务器保持禁用，提示里列出要添加的密钥', async () => {
    const { result } = setup();

    await act(() => result.current.install(request([input({ secret: true, required: true })])));

    expect(mocks.addConfig.mock.calls[0][0]).toMatchObject({
      enabled: false,
      headers: { Authorization: '{{secret:IO_ACME_DOCS_AUTHORIZATION}}' },
    });
    expect(mocks.toast).toHaveBeenCalledWith(
      expect.objectContaining({
        description: `mcpRegistryInstallNeedsSecretsDesc:${JSON.stringify({ name: 'docs', keys: 'IO_ACME_DOCS_AUTHORIZATION' })}`,
      }),
    );
  });
});
