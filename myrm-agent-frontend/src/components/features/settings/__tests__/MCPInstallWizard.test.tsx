import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { MCPRegistryInput, MCPRegistryServerDetail } from '@/services/mcpRegistry';
import type { MCPServiceConfig } from '@/store/config/types';

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api', () => ({ apiRequest }));

const stableT = (key: string, values?: Record<string, string | number>) =>
  values ? `${key}:${JSON.stringify(values)}` : key;
vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

import { MCPInstallWizard } from '../mcp/MCPInstallWizard';

const input = (overrides: Partial<MCPRegistryInput> & Pick<MCPRegistryInput, 'name'>): MCPRegistryInput => ({
  description: '',
  required: false,
  secret: false,
  default: null,
  choices: [],
  ...overrides,
});

const stdioDetail: MCPRegistryServerDetail = {
  qualifiedName: 'io.github.acme/git',
  displayName: 'Git Tools',
  description: 'Git tools',
  iconUrl: null,
  homepage: null,
  installable: true,
  transportType: 'stdio',
  command: 'npx',
  args: ['-y', '@acme/git@1.2.3'],
  env: { API_KEY: '{API_KEY}', REGION: '{REGION}', TEAM: '{TEAM}' },
  url: null,
  headers: {},
  inputs: [
    input({ name: 'API_KEY', description: 'Key from the dashboard', required: true, secret: true }),
    input({ name: 'REGION', choices: ['eu', 'us'], default: 'eu' }),
    input({ name: 'TEAM' }),
  ],
};

const remoteDetail: MCPRegistryServerDetail = {
  ...stdioDetail,
  transportType: 'streamable_http',
  command: null,
  args: [],
  env: {},
  url: 'https://mcp.acme.dev/git',
  headers: { Authorization: 'Bearer {token}' },
  inputs: [input({ name: 'token', required: true })],
};

const renderWizard = (detail: MCPRegistryServerDetail, onInstall = vi.fn(), onCancel = vi.fn()) => {
  apiRequest.mockResolvedValue(detail);
  render(<MCPInstallWizard qualifiedName={detail.qualifiedName} onInstall={onInstall} onCancel={onCancel} />);
  return { onInstall, onCancel };
};

const installedConfig = (onInstall: ReturnType<typeof vi.fn>) => onInstall.mock.calls[0][0] as MCPServiceConfig;

describe('MCPInstallWizard', () => {
  beforeEach(() => {
    apiRequest.mockReset();
  });

  it('shows what will run, where, and asks for the declared inputs', async () => {
    renderWizard(stdioDetail);

    expect(await screen.findByText('Git Tools')).toBeInTheDocument();
    expect(screen.getByText('npx -y @acme/git@1.2.3')).toBeInTheDocument();
    expect(screen.getByText('mcpRegistryCommand:')).toBeInTheDocument();
    expect(screen.getByText('mcpRegistryLocalRunNotice')).toBeInTheDocument();
    expect(screen.getByText('Key from the dashboard')).toBeInTheDocument();
    // Registry-flagged secrets are masked; the choice list is a select prefilled with the registry default.
    expect(screen.getByLabelText(/API_KEY/)).toHaveAttribute('type', 'password');
    expect(screen.getByLabelText(/API_KEY/)).toHaveAttribute('autocomplete', 'new-password');
    expect(screen.getByLabelText(/REGION/)).toHaveValue('eu');
    expect(screen.getByLabelText(/TEAM/)).toHaveAttribute('type', 'text');
  });

  it('refuses to install until required inputs are filled and names the missing ones', async () => {
    const { onInstall } = renderWizard(stdioDetail);

    fireEvent.click(await screen.findByText('mcpRegistryInstallAndScan'));

    expect(screen.getByText('mcpRegistryMissingRequired:{"fields":"API_KEY"}')).toBeInTheDocument();
    expect(onInstall).not.toHaveBeenCalled();
  });

  it('hands the filled recipe to the installer with env where the runtime reads it', async () => {
    const { onInstall } = renderWizard(stdioDetail);

    fireEvent.change(await screen.findByLabelText(/API_KEY/), { target: { value: 'sk-123' } });
    fireEvent.change(screen.getByLabelText(/REGION/), { target: { value: 'us' } });
    fireEvent.click(screen.getByText('mcpRegistryInstallAndScan'));

    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(1));
    const config = installedConfig(onInstall);
    expect(config).toMatchObject({ name: 'acme-git', type: 'stdio', command: 'npx', args: ['-y', '@acme/git@1.2.3'] });
    // TEAM was left blank, so it is not exported empty.
    expect(config.extra_params).toEqual({
      env: { API_KEY: 'sk-123', REGION: 'us' },
      registryQualifiedName: 'io.github.acme/git',
    });
  });

  it('describes a hosted server by its endpoint and installs it with the filled header', async () => {
    const { onInstall } = renderWizard(remoteDetail);

    expect(await screen.findByText('https://mcp.acme.dev/git')).toBeInTheDocument();
    expect(screen.getByText('mcpRegistryEndpoint:')).toBeInTheDocument();
    expect(screen.getByText('mcpRegistryRemoteNotice')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/token/), { target: { value: 'tok' } });
    fireEvent.click(screen.getByText('mcpRegistryInstallAndScan'));

    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(1));
    expect(installedConfig(onInstall)).toMatchObject({
      type: 'streamable_http',
      url: 'https://mcp.acme.dev/git',
      headers: { Authorization: 'Bearer tok' },
    });
  });

  it('keeps the form and shows the failure when the installer rejects, then allows a retry', async () => {
    const onInstall = vi.fn().mockRejectedValueOnce(new Error('scan service down')).mockResolvedValueOnce(undefined);
    renderWizard(remoteDetail, onInstall);

    fireEvent.change(await screen.findByLabelText(/token/), { target: { value: 'tok' } });
    fireEvent.click(screen.getByText('mcpRegistryInstallAndScan'));

    expect(await screen.findByText('scan service down')).toBeInTheDocument();
    expect(screen.getByLabelText(/token/)).toHaveValue('tok');

    fireEvent.click(screen.getByText('mcpRegistryInstallAndScan'));
    await waitFor(() => expect(onInstall).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText('scan service down')).not.toBeInTheDocument());
  });

  it('blocks a second click while the first install is still being scanned', async () => {
    let finish: () => void = () => undefined;
    const onInstall = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    renderWizard(remoteDetail, onInstall);

    fireEvent.change(await screen.findByLabelText(/token/), { target: { value: 'tok' } });
    const button = screen.getByText('mcpRegistryInstallAndScan').closest('button') as HTMLButtonElement;
    fireEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    fireEvent.click(button);

    expect(onInstall).toHaveBeenCalledTimes(1);
    finish();
    await waitFor(() => expect(button).toBeEnabled());
  });

  it('drops the previous form while another server loads, so it cannot be submitted against the wrong one', async () => {
    const hosted = { ...remoteDetail, qualifiedName: 'io.github.acme/hosted', displayName: 'Hosted' };
    let resolveHosted: (detail: MCPRegistryServerDetail) => void = () => undefined;
    apiRequest.mockImplementation((url: string) =>
      url.endsWith('/git')
        ? Promise.resolve(stdioDetail)
        : new Promise<MCPRegistryServerDetail>((resolve) => (resolveHosted = resolve)),
    );
    const { rerender } = render(
      <MCPInstallWizard qualifiedName="io.github.acme/git" onInstall={vi.fn()} onCancel={vi.fn()} />,
    );
    fireEvent.change(await screen.findByLabelText(/API_KEY/), { target: { value: 'sk-1' } });

    rerender(<MCPInstallWizard qualifiedName="io.github.acme/hosted" onInstall={vi.fn()} onCancel={vi.fn()} />);

    expect(screen.getByText('mcpRegistryLoadingDetail')).toBeInTheDocument();
    expect(screen.queryByLabelText(/API_KEY/)).not.toBeInTheDocument();

    resolveHosted(hosted);
    expect(await screen.findByText('Hosted')).toBeInTheDocument();
    expect(screen.getByLabelText(/token/)).toHaveValue('');
  });

  it('falls back to the placeholder when the publisher icon fails to load', async () => {
    renderWizard({ ...remoteDetail, iconUrl: 'https://cdn.acme.dev/git.png' });
    await screen.findByText('Git Tools');
    const icon = document.querySelector('img') as HTMLImageElement;
    expect(icon).toHaveAttribute('referrerpolicy', 'no-referrer');

    fireEvent.error(icon);

    expect(document.querySelector('img')).toBeNull();
    expect(screen.getByText('Git Tools')).toBeInTheDocument();
  });

  it('reports a failed lookup and lets the user go back', async () => {
    apiRequest.mockRejectedValue(new Error('This MCP server offers no remote endpoint or package'));
    const onCancel = vi.fn();
    render(<MCPInstallWizard qualifiedName="io.github.acme/git" onInstall={vi.fn()} onCancel={onCancel} />);

    expect(await screen.findByText('This MCP server offers no remote endpoint or package')).toBeInTheDocument();
    fireEvent.click(screen.getByText('mcpRegistryBackToList'));

    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
