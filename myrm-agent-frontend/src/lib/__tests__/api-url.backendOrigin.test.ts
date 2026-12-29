import { afterEach, describe, expect, it } from 'vitest';
import { getBackendOrigin } from '@/lib/api';
import { BACKEND_BASE_URL } from '@/lib/utils/backend-url';

const ENV_KEYS = ['NEXT_PUBLIC_DEPLOY_MODE', 'NEXT_PUBLIC_BACKEND_BASE_URL'] as const;

interface PageSetup {
  origin: string;
  hostname: string;
  tauri?: boolean;
  env?: Partial<Record<(typeof ENV_KEYS)[number], string>>;
}

const originalEnv = Object.fromEntries(ENV_KEYS.map((key) => [key, process.env[key]]));
const originalWindow = globalThis.window;

/** Real deploy-mode and backend-url run unmocked; only the page and the build-time env are staged. */
function openPage({ origin, hostname, tauri = false, env = {} }: PageSetup): void {
  for (const key of ENV_KEYS) {
    delete process.env[key];
  }
  Object.assign(process.env, env);
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: {
      ...originalWindow,
      ...(tauri ? { __TAURI__: {} } : {}),
      location: { origin, hostname },
      localStorage: { getItem: () => null, setItem: () => undefined },
    },
  });
}

describe('getBackendOrigin', () => {
  afterEach(() => {
    for (const key of ENV_KEYS) {
      const value = originalEnv[key];
      if (value === undefined) {
        delete process.env[key];
      } else {
        process.env[key] = value;
      }
    }
    Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow });
  });

  it('is the page origin for a local web page, where the backend base is empty and reached through the proxy', () => {
    openPage({ origin: 'http://localhost:3000', hostname: 'localhost' });

    expect(BACKEND_BASE_URL.toString()).toBe('');
    expect(getBackendOrigin()).toBe('http://localhost:3000');
  });

  it('is the page origin when the page is opened over the LAN', () => {
    openPage({
      origin: 'http://192.168.1.20:3000',
      hostname: '192.168.1.20',
      env: { NEXT_PUBLIC_DEPLOY_MODE: 'local' },
    });

    expect(getBackendOrigin()).toBe('http://192.168.1.20:3000');
  });

  it('is the loopback sidecar in the desktop release, whose window sits on the static SPA host', () => {
    openPage({ origin: 'http://127.0.0.1:13000', hostname: '127.0.0.1', tauri: true });

    expect(BACKEND_BASE_URL.toString()).toBe('http://127.0.0.1:8080');
    expect(getBackendOrigin()).toBe('http://127.0.0.1:8080');
  });

  it('is the sidecar backend when the desktop window is not on a loopback address', () => {
    openPage({ origin: 'http://tauri.localhost', hostname: 'tauri.localhost', tauri: true });

    expect(getBackendOrigin()).toBe('http://127.0.0.1:8080');
  });

  it('resolves the same-origin CP proxy backend in a sandbox build', () => {
    openPage({
      origin: 'https://app.example.com',
      hostname: 'app.example.com',
      env: { NEXT_PUBLIC_DEPLOY_MODE: 'sandbox' },
    });

    expect(BACKEND_BASE_URL.toString()).toBe('/proxy/me');
    expect(getBackendOrigin()).toBe('https://app.example.com/proxy/me');
  });

  it('is the configured backend for a cloud deployment, without a trailing slash', () => {
    openPage({
      origin: 'https://app.example.com',
      hostname: 'app.example.com',
      env: { NEXT_PUBLIC_DEPLOY_MODE: 'sandbox', NEXT_PUBLIC_BACKEND_BASE_URL: 'https://backend.example.com/' },
    });

    expect(getBackendOrigin()).toBe('https://backend.example.com');
  });

  it('returns a real string, which a caller can safely test for emptiness', () => {
    openPage({ origin: 'http://localhost:3000', hostname: 'localhost' });

    expect(typeof getBackendOrigin()).toBe('string');
  });
});
