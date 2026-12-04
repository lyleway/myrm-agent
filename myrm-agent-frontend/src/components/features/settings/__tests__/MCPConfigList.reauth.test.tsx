/** @vitest-environment jsdom */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { MCPServiceConfig } from '@/store/config/types';
import type { MCPOAuthStatusMap } from '@/services/llm-config';

const mocks = vi.hoisted(() => ({
  getMCPOAuthStatus: vi.fn(),
  startMCPOAuth: vi.fn(),
}));

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/store/useConfigStore', () => ({ default: () => ({}) }));
vi.mock('@/hooks/shared/useToast', () => ({ useToast: () => ({ toast: vi.fn() }) }));
vi.mock('@/lib/api', () => ({ getBackendOrigin: () => 'http://localhost:3000' }));
vi.mock('@/lib/deploy-mode', () => ({ isTauriRuntime: () => false }));
vi.mock('@/services/llm-config', () => ({
  startMCPOAuth: mocks.startMCPOAuth,
  checkMCPOAuthStateStatus: vi.fn(),
  disconnectMCPOAuth: vi.fn(),
  getMCPOAuthStatus: mocks.getMCPOAuthStatus,
}));

import { MCPConfigList } from '../mcp/MCPConfigList';

const oauthServer = (name: string): MCPServiceConfig => ({
  name,
  type: 'streamable_http',
  url: 'https://mcp.example.com/mcp',
  description: 'A service',
  enabled: true,
  oauth: {
    authorizationEndpoint: 'https://auth.example.com/authorize',
    tokenEndpoint: 'https://auth.example.com/token',
    clientId: 'client',
  },
});

const renderList = (configs: MCPServiceConfig[], status: MCPOAuthStatusMap) => {
  mocks.getMCPOAuthStatus.mockResolvedValue(status);
  render(
    <MCPConfigList
      configs={configs}
      mcpStatus={{}}
      onAddConfig={vi.fn()}
      onEditConfig={vi.fn()}
      onToggleConfig={vi.fn()}
      onDeleteConfirm={vi.fn()}
      onShowImport={vi.fn()}
    />,
  );
};

describe('MCP 服务列表的 OAuth 徽标反映服务器是否拒绝凭据', () => {
  beforeEach(() => {
    mocks.getMCPOAuthStatus.mockReset();
    mocks.startMCPOAuth.mockReset();
  });

  it('shows the plain OAuth badge and Disconnect while the credentials are accepted', async () => {
    renderList([oauthServer('svc')], { svc: { connected: true, reauth_required: false, scope: null } });

    expect(await screen.findByText('mcpOAuthDisconnect')).toBeTruthy();
    expect(screen.getByText('OAuth')).toBeTruthy();
    expect(screen.queryByText('mcpOAuthReauthRequired')).toBeNull();
  });

  it('asks for re-authorization when the server refused the credentials', async () => {
    renderList([oauthServer('svc')], { svc: { connected: true, reauth_required: true, scope: null } });

    expect(await screen.findByText('mcpOAuthReauthRequired')).toBeTruthy();
    expect(screen.getByText('mcpOAuthAuthorize')).toBeTruthy();
    expect(screen.queryByText('mcpOAuthDisconnect')).toBeNull();
    expect(screen.queryByText('OAuth')).toBeNull();
  });

  it('asks for re-authorization when the refusal left no stored token at all', async () => {
    renderList([oauthServer('svc')], { svc: { connected: false, reauth_required: true, scope: null } });

    expect(await screen.findByText('mcpOAuthReauthRequired')).toBeTruthy();
    expect(screen.getByText('mcpOAuthAuthorize')).toBeTruthy();
  });

  it('shows no OAuth state for a server that has no OAuth settings and never asks for it', async () => {
    const plain: MCPServiceConfig = { ...oauthServer('plain'), oauth: null };
    renderList([plain], { plain: { connected: false, reauth_required: true, scope: null } });

    await waitFor(() => expect(screen.getByText('plain')).toBeTruthy());
    expect(mocks.getMCPOAuthStatus).not.toHaveBeenCalled();
    expect(screen.queryByText('mcpOAuthReauthRequired')).toBeNull();
    expect(screen.queryByText('mcpOAuthAuthorize')).toBeNull();
  });

  it('names the server address and an absolute callback address when starting the authorization', async () => {
    mocks.startMCPOAuth.mockResolvedValue({
      authorization_url: 'https://auth.example.com/authorize?state=s',
      state: 's',
    });
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);
    renderList([oauthServer('svc')], { svc: { connected: true, reauth_required: true, scope: null } });

    fireEvent.click(await screen.findByText('mcpOAuthAuthorize'));

    await waitFor(() => expect(mocks.startMCPOAuth).toHaveBeenCalledTimes(1));
    expect(mocks.startMCPOAuth.mock.calls[0][0]).toMatchObject({
      server_name: 'svc',
      server_url: 'https://mcp.example.com/mcp',
      redirect_uri: 'http://localhost:3000/api/v1/integrations/mcp/oauth/callback',
    });
    openSpy.mockRestore();
  });

  it('does not start an authorization for a server that has no address', async () => {
    const noAddress: MCPServiceConfig = { ...oauthServer('svc'), url: null };
    renderList([noAddress], { svc: { connected: true, reauth_required: true, scope: null } });

    fireEvent.click(await screen.findByText('mcpOAuthAuthorize'));

    expect(mocks.startMCPOAuth).not.toHaveBeenCalled();
  });
});
