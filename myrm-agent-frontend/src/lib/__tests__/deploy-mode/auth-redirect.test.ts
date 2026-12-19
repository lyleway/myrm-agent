import { afterEach, describe, expect, it } from 'vitest';

import { type AuthFailure, shouldRedirectToLoginOnAuthFailure } from '@/lib/deploy-mode';

const FAILURES: readonly AuthFailure[] = ['unauthenticated', 'forbidden'];
const ORDINARY_PAGE = { pairedPhoneSurface: false };
const PAIRED_PHONE_SURFACE = { pairedPhoneSurface: true };

describe('shouldRedirectToLoginOnAuthFailure', () => {
  const originalWindow = globalThis.window;
  const originalEnvMode = process.env.NEXT_PUBLIC_DEPLOY_MODE;

  afterEach(() => {
    if (originalEnvMode === undefined) {
      delete process.env.NEXT_PUBLIC_DEPLOY_MODE;
    } else {
      process.env.NEXT_PUBLIC_DEPLOY_MODE = originalEnvMode;
    }
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: originalWindow,
    });
  });

  it.each(FAILURES)('returns true for sandbox build on %s', (failure) => {
    process.env.NEXT_PUBLIC_DEPLOY_MODE = 'sandbox';
    expect(shouldRedirectToLoginOnAuthFailure(failure, ORDINARY_PAGE)).toBe(true);
  });

  it.each(FAILURES)('keeps redirecting in a sandbox build on %s, the paired phone surface included', (failure) => {
    process.env.NEXT_PUBLIC_DEPLOY_MODE = 'sandbox';
    expect(shouldRedirectToLoginOnAuthFailure(failure, PAIRED_PHONE_SURFACE)).toBe(true);
  });

  it.each(FAILURES)('returns false for local build on %s', (failure) => {
    process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
    expect(shouldRedirectToLoginOnAuthFailure(failure, ORDINARY_PAGE)).toBe(false);
  });

  it.each(FAILURES)('returns true when Tauri desktop has active remote gateway on %s', (failure) => {
    const cfg = JSON.stringify({ enabled: true, url: 'https://remote.example.com' });
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        __TAURI__: {},
        location: { hostname: 'desktop.myrm.local' },
        localStorage: {
          getItem: (k: string) => (k === 'myrm-remote-gateway' ? cfg : null),
          setItem: () => undefined,
          removeItem: () => undefined,
        },
      },
    });
    expect(shouldRedirectToLoginOnAuthFailure(failure, ORDINARY_PAGE)).toBe(true);
  });

  it.each(FAILURES)('returns false for Tauri desktop without remote gateway on %s', (failure) => {
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        __TAURI__: {},
        location: { hostname: 'desktop.myrm.local' },
        localStorage: {
          getItem: () => null,
          setItem: () => undefined,
          removeItem: () => undefined,
        },
      },
    });
    expect(shouldRedirectToLoginOnAuthFailure(failure, ORDINARY_PAGE)).toBe(false);
  });

  describe('in a local build, for a browser tab', () => {
    const NETWORK_HOSTS = ['192.168.1.50', '10.0.0.8', '100.101.102.103', 'my-mac.local', 'demo.trycloudflare.com'];
    const openPageAt = (hostname: string) =>
      Object.defineProperty(globalThis, 'window', { configurable: true, value: { location: { hostname } } });

    it.each(NETWORK_HOSTS)(
      'redirects an unauthenticated visitor that reaches this server over the network (%s): it has no other way to the login page',
      (hostname) => {
        process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
        openPageAt(hostname);
        expect(shouldRedirectToLoginOnAuthFailure('unauthenticated', ORDINARY_PAGE)).toBe(true);
      },
    );

    it.each(['192.168.1.50', 'demo.trycloudflare.com'])(
      'keeps a forbidden visitor on the page (%s): a feature or permission refusal is not lifted by signing in again',
      (hostname) => {
        process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
        openPageAt(hostname);
        expect(shouldRedirectToLoginOnAuthFailure('forbidden', ORDINARY_PAGE)).toBe(false);
      },
    );

    it.each(NETWORK_HOSTS)(
      'keeps a paired phone on its remote surface (%s): it holds a pair token, not the password, and its 401s come from requests outside the token',
      (hostname) => {
        process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
        openPageAt(hostname);
        for (const failure of FAILURES) {
          expect(shouldRedirectToLoginOnAuthFailure(failure, PAIRED_PHONE_SURFACE)).toBe(false);
        }
      },
    );

    it.each(['127.0.0.1', 'localhost'])('never redirects on loopback (%s), which is never challenged', (hostname) => {
      process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
      openPageAt(hostname);
      for (const failure of FAILURES) {
        expect(shouldRedirectToLoginOnAuthFailure(failure, ORDINARY_PAGE)).toBe(false);
      }
    });

    it('never redirects when there is no page (server render)', () => {
      process.env.NEXT_PUBLIC_DEPLOY_MODE = 'local';
      Object.defineProperty(globalThis, 'window', { configurable: true, value: undefined });
      for (const failure of FAILURES) {
        expect(shouldRedirectToLoginOnAuthFailure(failure, ORDINARY_PAGE)).toBe(false);
      }
    });
  });
});
