/** @vitest-environment jsdom */
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { McpRegistryInstallRequest } from '@/lib/utils/mcp-config';
import type { MCPRegistryServer } from '@/services/mcpRegistry';
import type { MCPServiceConfig } from '@/store/config/types';

const mocks = vi.hoisted(() => ({
  store: {
    mcpConfigs: [] as MCPServiceConfig[],
    orgMcpConfigs: [] as MCPServiceConfig[],
    setMCPConfigs: vi.fn(),
    addMCPConfig: vi.fn(),
    initConfig: vi.fn(),
  },
  toast: vi.fn(),
  /** The registry server the browser stub offers; the wizard stub installs its first option. */
  offered: null as MCPRegistryServer | null,
}));

const stableT = (key: string, values?: Record<string, string>) => (values ? `${key}:${JSON.stringify(values)}` : key);

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/store/useConfigStore', () => ({ default: () => mocks.store }));
vi.mock('@/hooks/shared/useToast', () => ({ useToast: () => ({ toast: mocks.toast }) }));
vi.mock('@/hooks/settings/useMcpSecurityGate', () => ({
  gateMcpConfigBatch: vi.fn().mockResolvedValue({ blocked: null, needsAcknowledgement: null, scanResults: [] }),
  buildLastScanSummary: vi.fn(),
}));
vi.mock('../MCPConfigForm', () => ({ default: () => null }));
vi.mock('../mcp/MCPScanAckDialog', () => ({ MCPScanAckDialog: () => null }));
vi.mock('../mcp/MCPRegistryBrowser', () => ({
  MCPRegistryBrowser: ({ onSelectInstall }: { onSelectInstall: (server: MCPRegistryServer) => void }) => (
    <button onClick={() => onSelectInstall(mocks.offered as MCPRegistryServer)}>pick</button>
  ),
}));
vi.mock('../mcp/MCPInstallWizard', () => ({
  MCPInstallWizard: ({
    server,
    onInstall,
  }: {
    server: MCPRegistryServer;
    onInstall: (request: McpRegistryInstallRequest) => Promise<void>;
  }) => (
    <button onClick={() => void onInstall({ server, option: server.installOptions[0], values: {} })}>install</button>
  ),
}));
vi.mock('../sections/SettingsSection', () => ({
  default: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));

import MCPSection from '../sections/ai-tools/MCPSection';

const service = (name: string): MCPServiceConfig => ({
  name,
  type: 'sse',
  url: 'https://mcp.example.com/sse',
  description: 'A service',
  enabled: true,
});

const registryServer = (displayName: string, qualifiedName: string): MCPRegistryServer => ({
  qualifiedName,
  displayName,
  description: 'A service',
  version: '1.0.0',
  iconUrl: null,
  homepage: null,
  installOptions: [
    {
      transport: 'streamable_http',
      url: 'https://mcp.example.com/mcp',
      command: null,
      args: [],
      env: {},
      headers: {},
      inputs: [],
    },
  ],
});

/** Installs `offered` from the registry tab while `installed` are configured; resolves to the config the store got. */
const installFromRegistry = async (installed: string[], offered: MCPRegistryServer): Promise<MCPServiceConfig> => {
  mocks.store.mcpConfigs = installed.map(service);
  mocks.offered = offered;
  render(<MCPSection />);
  fireEvent.click(screen.getByText('mcpTabRegistry'));
  fireEvent.click(screen.getByText('pick'));
  fireEvent.click(screen.getByText('install'));
  await waitFor(() => expect(mocks.store.addMCPConfig).toHaveBeenCalledTimes(1));
  return mocks.store.addMCPConfig.mock.calls[0][0] as MCPServiceConfig;
};

describe('MCPSection 注册表安装的命名', () => {
  beforeEach(() => {
    mocks.store.addMCPConfig.mockClear();
    mocks.toast.mockClear();
  });

  it.each([
    {
      installed: ['my_api'],
      offered: 'my-api',
      qualifiedName: 'io.acme/api',
      expected: 'my-api-2',
      why: '只差符号的名字占着同一个身份，要编号',
    },
    {
      installed: ['my_api', 'my-api-2'],
      offered: 'my-api',
      qualifiedName: 'io.acme/api',
      expected: 'my-api-3',
      why: '编号也按身份判断是否被占',
    },
    {
      installed: ['github'],
      offered: 'docs',
      qualifiedName: 'io.acme/docs',
      expected: 'docs',
      why: '没有冲突的名字原样保留',
    },
    {
      installed: ['mcp-server'],
      offered: '天气',
      qualifiedName: '天气/天气',
      expected: 'mcp-server-2',
      why: '显示名与标识里都没有可用字符时用通用名，同样要避开已有的服务器',
    },
  ])('$why：已有 $installed，安装 $offered 得到 $expected', async ({ installed, offered, qualifiedName, expected }) => {
    const added = await installFromRegistry(installed, registryServer(offered, qualifiedName));

    expect(added.name).toBe(expected);
    expect(mocks.toast).toHaveBeenCalledWith(
      expect.objectContaining({ description: `mcpRegistryInstallSuccessDesc:${JSON.stringify({ name: expected })}` }),
    );
  });

  it('装好后回到「已安装」页，注册中心页不再停留在安装向导', async () => {
    await installFromRegistry([], registryServer('docs', 'io.acme/docs'));

    expect(screen.queryByText('install')).toBeNull();
    expect(screen.queryByText('pick')).toBeNull();
  });
});
