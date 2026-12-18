/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { MCPRegistryInput, MCPRegistryInstallOption, MCPRegistryServer } from '@/services/mcpRegistry';

const stableT = (key: string, values?: Record<string, string>) => (values ? `${key}:${JSON.stringify(values)}` : key);

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

import { MCPInstallWizard } from '../mcp/MCPInstallWizard';

const input = (overrides: Partial<MCPRegistryInput>): MCPRegistryInput => ({
  target: 'env',
  name: 'REGION',
  description: '',
  required: false,
  secret: false,
  default: null,
  choices: [],
  ...overrides,
});

const remote = (inputs: MCPRegistryInput[] = []): MCPRegistryInstallOption => ({
  transport: 'streamable_http',
  url: 'https://mcp.acme.dev/mcp',
  command: null,
  args: [],
  env: {},
  headers: {},
  inputs,
});

const local = (inputs: MCPRegistryInput[] = []): MCPRegistryInstallOption => ({
  transport: 'stdio',
  url: null,
  command: 'npx',
  args: ['-y', '@acme/docs@1.2.3'],
  env: {},
  headers: {},
  inputs,
});

const server = (...installOptions: MCPRegistryInstallOption[]): MCPRegistryServer => ({
  qualifiedName: 'io.acme/docs',
  displayName: 'Acme Docs',
  description: 'Search the docs',
  version: '1.2.3',
  iconUrl: null,
  homepage: 'https://acme.dev',
  installOptions,
});

const onInstall = vi.fn<(request: unknown) => Promise<void>>();
const onCancel = vi.fn();

const open = (chosen: MCPRegistryServer) =>
  render(<MCPInstallWizard server={chosen} onInstall={onInstall} onCancel={onCancel} />);

const install = () => fireEvent.click(screen.getByText('mcpRegistryInstallAndScan'));

describe('MCPInstallWizard', () => {
  beforeEach(() => {
    cleanup();
    onInstall.mockReset().mockResolvedValue(undefined);
    onCancel.mockReset();
  });

  it('展示服务器、第三方未审核的提示与它将写入的端点；托管服务不出现本地运行提示', () => {
    open(server(remote()));

    expect(screen.getByText('Acme Docs')).toBeTruthy();
    expect(screen.getByText('io.acme/docs · v1.2.3')).toBeTruthy();
    expect(screen.getByText('https://mcp.acme.dev/mcp')).toBeTruthy();
    expect(screen.getByText('mcpRegistryThirdPartyNotice')).toBeTruthy();
    expect(screen.queryByText('mcpRegistryLocalRunNotice')).toBeNull();
    expect(screen.getByRole('link', { name: /mcpRegistryDetails/ }).getAttribute('href')).toBe('https://acme.dev');
  });

  it('点安装才交出请求：选中的方式、服务器与用户的填写', async () => {
    const chosen = server(remote());
    open(chosen);

    install();

    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(1));
    expect(onInstall).toHaveBeenCalledWith({ server: chosen, option: chosen.installOptions[0], values: {} });
  });

  it('有多种方式时可以切换；本地运行才显示它的命令行与运行提示，表单随方式重置', async () => {
    const chosen = server(
      remote([input({ name: 'X-Region', target: 'header' })]),
      local([input({ name: 'ACME_MODE' })]),
    );
    open(chosen);
    expect(screen.getByLabelText('X-Region')).toBeTruthy();
    expect(screen.getByText('npx -y @acme/docs@1.2.3')).toBeTruthy();

    fireEvent.click(screen.getByRole('radio', { name: /mcpRegistryOptionLocal/ }));

    expect(screen.getByText('mcpRegistryLocalRunNotice')).toBeTruthy();
    expect(screen.queryByLabelText('X-Region')).toBeNull();
    fireEvent.change(screen.getByLabelText('ACME_MODE'), { target: { value: 'readonly' } });
    install();
    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(1));
    expect(onInstall).toHaveBeenCalledWith({
      server: chosen,
      option: chosen.installOptions[1],
      values: { ACME_MODE: 'readonly' },
    });
  });

  it('必填项没填就不安装并指出缺哪些；默认值预先填好', async () => {
    open(
      server(remote([input({ name: 'ACME_REGION', required: true }), input({ name: 'ACME_TIER', default: 'free' })])),
    );

    install();

    expect(
      await screen.findByText(`mcpRegistryMissingRequired:${JSON.stringify({ fields: 'ACME_REGION' })}`),
    ).toBeTruthy();
    expect(onInstall).not.toHaveBeenCalled();
    expect((screen.getByLabelText('ACME_TIER') as HTMLInputElement).value).toBe('free');

    fireEvent.change(screen.getByLabelText(/ACME_REGION/), { target: { value: ' eu ' } });
    install();
    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(1));
    expect(onInstall.mock.calls[0][0]).toMatchObject({ values: { ACME_REGION: ' eu ', ACME_TIER: 'free' } });
  });

  it('有限选项用下拉选择', async () => {
    open(server(remote([input({ name: 'ACME_TIER', choices: ['free', 'pro'] })])));

    const select = screen.getByLabelText('ACME_TIER') as HTMLSelectElement;
    expect(select.tagName).toBe('SELECT');
    fireEvent.change(select, { target: { value: 'pro' } });
    install();

    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(1));
    expect(onInstall.mock.calls[0][0]).toMatchObject({ values: { ACME_TIER: 'pro' } });
  });

  it('凭据不给输入框：只列出它们将存放的密钥名与是否必填', () => {
    open(
      server(
        remote([
          input({ name: 'Authorization', target: 'header', secret: true, required: true, description: 'Bearer token' }),
          input({ name: 'ACME_TEAM', target: 'env', secret: true }),
        ]),
      ),
    );

    expect(screen.getByText('IO_ACME_DOCS_AUTHORIZATION')).toBeTruthy();
    expect(screen.getByText('Bearer token')).toBeTruthy();
    expect(screen.getByText('ACME_TEAM')).toBeTruthy();
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.getByText('mcpRegistrySecretsHint')).toBeTruthy();
  });

  it('安装失败时留在向导里，给出提示并允许重试', async () => {
    onInstall.mockRejectedValueOnce(new Error('network down'));
    open(server(remote()));

    install();

    expect(await screen.findByText('mcpRegistryInstallFailed')).toBeTruthy();
    install();
    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText('mcpRegistryInstallFailed')).toBeNull());
  });

  it('安装进行时按钮被禁用，重复点击不会再提交一次；结束后恢复', async () => {
    let finish: () => void = () => {};
    onInstall.mockImplementationOnce(() => new Promise<void>((resolve) => (finish = resolve)));
    open(server(remote()));
    const button = screen.getByRole('button', { name: /mcpRegistryInstallAndScan/ }) as HTMLButtonElement;

    install();
    await waitFor(() => expect(button.disabled).toBe(true));
    install();

    expect(onInstall).toHaveBeenCalledTimes(1);
    finish();
    await waitFor(() => expect(button.disabled).toBe(false));
  });

  it('返回与取消都回到列表', () => {
    open(server(remote()));

    fireEvent.click(screen.getByText('mcpRegistryBackToList'));
    fireEvent.click(screen.getByText('mcpCancel'));

    expect(onCancel).toHaveBeenCalledTimes(2);
  });
});
