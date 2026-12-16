import { describe, expect, it } from 'vitest';
import {
  authRedirectQueryParam,
  buildAuthLoginPath,
  buildAuthLoginPathForPage,
  readAuthRedirectParam,
  sanitizeAuthRedirectPath,
} from '@/lib/auth-redirect';

describe('auth-redirect', () => {
  it('allows safe internal paths', () => {
    expect(sanitizeAuthRedirectPath('/settings')).toBe('/settings');
    expect(sanitizeAuthRedirectPath('/chat?agent=1')).toBe('/chat?agent=1');
  });

  it('blocks open redirects', () => {
    expect(sanitizeAuthRedirectPath('https://evil.com')).toBeNull();
    expect(sanitizeAuthRedirectPath('//evil.com')).toBeNull();
    expect(sanitizeAuthRedirectPath('')).toBeNull();
    expect(sanitizeAuthRedirectPath(null)).toBeNull();
  });

  it('buildAuthLoginPath omits redirect for home', () => {
    expect(buildAuthLoginPath('/')).toBe('/auth/login');
    expect(buildAuthLoginPath(null)).toBe('/auth/login');
  });

  it('buildAuthLoginPath preserves post-auth return target', () => {
    expect(buildAuthLoginPath('/subscription')).toBe(`/auth/login?${authRedirectQueryParam('/subscription')}`);
  });

  it('readAuthRedirectParam round-trips through URLSearchParams', () => {
    const params = new URLSearchParams(authRedirectQueryParam('/memory'));
    expect(readAuthRedirectParam(params)).toBe('/memory');
  });

  it('buildAuthLoginPathForPage returns to the page with its query and keeps the fragment in the browser', () => {
    const pairingLink = { pathname: '/chat', search: '?tab=cron', hash: '#e2ee=desktop-key&pair=secret-token' };
    const loginPath = buildAuthLoginPathForPage(pairingLink);

    expect(loginPath).toBe(`/auth/login?${authRedirectQueryParam('/chat?tab=cron')}`);
    expect(loginPath).not.toContain('secret-token');
  });

  it('buildAuthLoginPathForPage names no return target for home or for an address that could leave the app', () => {
    expect(buildAuthLoginPathForPage({ pathname: '/', search: '' })).toBe('/auth/login');
    expect(buildAuthLoginPathForPage({ pathname: '/go', search: '?next=https://evil.com' })).toBe('/auth/login');
  });
});
