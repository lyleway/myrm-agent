/** @vitest-environment jsdom */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { MCPServiceConfig } from '@/store/config/types';

const mocks = vi.hoisted(() => ({
  startMCPOAuth: vi.fn(),
  writeToClipboard: vi.fn(),
}));

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/store/useConfigStore', () => ({ default: () => ({}) }));
vi.mock('@/hooks/shared/useToast', () => ({ useToast: () => ({ toast: vi.fn() }) }));
vi.mock('@/lib/utils/clipboardUtils', () => ({ writeToClipboard: mocks.writeToClipboard }));
vi.mock('@/services/llm-config', () => ({
  startMCPOAuth: mocks.startMCPOAuth,
  checkMCPOAuthStateStatus: vi.fn(),
  disconnectMCPOAuth: vi.fn(),
  getMCPOAuthStatus: vi.fn().mockResolvedValue({ svc: { connected: false, reauth_required: true, scope: null } }),
}));
// The real URL layer (deploy-mode, BACKEND_BASE_URL, getBackendOrigin) runs; only the heavy request module is cut away.
vi.mock('@/lib/api', async () => {
  const { getBackendOrigin } = await import('@/lib/api-url');
  return { getBackendOrigin };
});

import { MCPConfigList } from '../mcp/MCPConfigList';
import { MCPOAuthSection } from '../mcp/MCPOAuthSection';

const CALLBACK_PATH = '/api/v1/integrations/mcp/oauth/callback';
const ENV_KEYS = ['NEXT_PUBLIC_DEPLOY_MODE', 'NEXT_PUBLIC_BACKEND_BASE_URL'] as const;
const originalEnv = Object.fromEntries(ENV_KEYS.map((key) => [key, process.env[key]]));

const oauthServer: MCPServiceConfig = {
  name: 'svc',
  type: 'streamable_http',
  url: 'https://mcp.example.com/mcp',
  description: 'A service',
  enabled: true,
  oauth: {
    authorizationEndpoint: 'https://auth.example.com/authorize',
    tokenEndpoint: 'https://auth.example.com/token',
    clientId: 'client',
  },
};

/** Click Authorize in the list and return the `redirect_uri` the authorization request carried. */
async function requestedRedirectUri(): Promise<string> {
  mocks.startMCPOAuth.mockResolvedValue({
    authorization_url: 'https://auth.example.com/authorize?state=s',
    state: 's',
  });
  const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);
  render(
    <MCPConfigList
      configs={[oauthServer]}
      mcpStatus={{}}
      onAddConfig={vi.fn()}
      onEditConfig={vi.fn()}
      onToggleConfig={vi.fn()}
      onDeleteConfirm={vi.fn()}
      onShowImport={vi.fn()}
    />,
  );
  fireEvent.click(await screen.findByText('mcpOAuthAuthorize'));
  await waitFor(() => expect(mocks.startMCPOAuth).toHaveBeenCalledTimes(1));
  openSpy.mockRestore();
  return mocks.startMCPOAuth.mock.calls[0][0].redirect_uri as string;
}

/** The section opens by itself because the server already has OAuth settings. */
function renderOAuthSection(): void {
  render(<MCPOAuthSection formData={oauthServer} onFormDataChange={vi.fn()} />);
}

describe('MCP OAuth 回调地址：授权请求与表单展示同源同值', () => {
  beforeEach(() => {
    mocks.startMCPOAuth.mockReset();
    mocks.writeToClipboard.mockReset();
    for (const key of ENV_KEYS) {
      delete process.env[key];
    }
  });

  afterEach(() => {
    for (const key of ENV_KEYS) {
      const value = originalEnv[key];
      if (value === undefined) {
        delete process.env[key];
      } else {
        process.env[key] = value;
      }
    }
  });

  it('local mode: the request carries an absolute address on the page origin, never the bare path', async () => {
    const redirectUri = await requestedRedirectUri();

    expect(redirectUri).toBe(`${window.location.origin}${CALLBACK_PATH}`);
    expect(redirectUri.startsWith('http')).toBe(true);
  });

  it('cloud deployment: the request carries the configured backend address', async () => {
    process.env.NEXT_PUBLIC_DEPLOY_MODE = 'sandbox';
    process.env.NEXT_PUBLIC_BACKEND_BASE_URL = 'https://backend.example.com';

    expect(await requestedRedirectUri()).toBe(`https://backend.example.com${CALLBACK_PATH}`);
  });

  it('the form shows the very address the request carries, and Copy writes that address', async () => {
    const redirectUri = await requestedRedirectUri();

    renderOAuthSection();

    expect(screen.getByText(redirectUri)).toBeTruthy();
    fireEvent.click(screen.getByLabelText('mcpOAuthRedirectUriCopy'));
    expect(mocks.writeToClipboard).toHaveBeenCalledWith(redirectUri);
  });

  it('the form tells the user where to register the address', () => {
    renderOAuthSection();

    expect(screen.getByText('mcpOAuthRedirectUri')).toBeTruthy();
    expect(screen.getByText('mcpOAuthRedirectUriHint')).toBeTruthy();
  });
});
