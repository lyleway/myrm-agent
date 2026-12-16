/** @vitest-environment jsdom */
/**
 * The page-wide fetch interceptor sends a 401 from the API to the login page and brings the visitor back to the page
 * they were on once they are signed in, leaving the address fragment behind; a paired phone on the remote surface and
 * a 401 from anywhere else are not its business. The deployment-mode logic and the page checks are the real ones, only
 * the transport is stubbed.
 */

import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import AuthInitializer from '../auth-initializer';

vi.mock('next/navigation', () => ({
  usePathname: () => '/chat',
}));
vi.mock('@/store/useAuthStore', () => ({
  default: () => ({ isInitialized: true, initAuth: vi.fn(), initTauriLocalUser: vi.fn() }),
}));
vi.mock('../auth-callback', () => ({
  default: () => null,
}));

const LAN_HOST = '192.168.1.50';
const PAIRING_FRAGMENT = '#e2ee=desktop-key&pair=secret-token';

describe('AuthInitializer fetch interceptor', () => {
  const originalLocation = window.location;
  const originalFetch = window.fetch;
  const originalDeployMode = process.env.NEXT_PUBLIC_DEPLOY_MODE;
  const network = vi.fn<typeof fetch>();

  /** Opens `pathname` as the current page, reached over the LAN. */
  function openPage(pathname: string, search = '', hash = ''): void {
    Object.defineProperty(window, 'location', {
      value: { hostname: LAN_HOST, pathname, search, hash, href: '' },
      writable: true,
    });
  }

  beforeEach(() => {
    process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
    window.fetch = network;
  });

  afterEach(() => {
    network.mockReset();
    window.fetch = originalFetch;
    Object.defineProperty(window, 'location', { value: originalLocation, writable: true });
    if (originalDeployMode === undefined) {
      delete process.env.NEXT_PUBLIC_DEPLOY_MODE;
    } else {
      process.env.NEXT_PUBLIC_DEPLOY_MODE = originalDeployMode;
    }
  });

  it('sends a 401 from the API to the login page, which returns to this page afterwards', async () => {
    openPage('/chat', '?agent=7');
    network.mockResolvedValueOnce(new Response(null, { status: 401 }));
    render(<AuthInitializer />);

    await window.fetch('/api/v1/chats');

    expect(window.location.href).toBe('/auth/login?redirect=%2Fchat%3Fagent%3D7');
  });

  it('leaves the address fragment out of the way back: it is the part of an address that no server may see', async () => {
    openPage('/chat', '?agent=7', PAIRING_FRAGMENT);
    network.mockResolvedValueOnce(new Response(null, { status: 401 }));
    render(<AuthInitializer />);

    await window.fetch('/api/v1/chats');

    expect(window.location.href).toBe('/auth/login?redirect=%2Fchat%3Fagent%3D7');
  });

  it.each(['/mobile', '/mobile/status/c-1'])(
    "leaves a 401 on the paired phone's remote surface (%s) alone: the page shell also asks for things outside the pair token",
    async (pathname) => {
      openPage(pathname, '', PAIRING_FRAGMENT);
      network.mockResolvedValueOnce(new Response(null, { status: 401 }));
      render(<AuthInitializer />);

      await window.fetch('/api/v1/notifications/stream');

      expect(window.location.href).toBe('');
    },
  );

  it('leaves a 401 from outside the API alone', async () => {
    openPage('/chat', '?agent=7');
    network.mockResolvedValueOnce(new Response(null, { status: 401 }));
    render(<AuthInitializer />);

    await window.fetch('/some/page');

    expect(window.location.href).toBe('');
  });
});
