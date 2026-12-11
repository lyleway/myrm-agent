/**
 * @vitest-environment node
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  resolveClipNotifyPayload,
  resolveClipRejectMessageKey,
  shouldStoreClipNotifyDeepLink,
} from '../../../../../myrm-agent-extension/src/wiki/clip_notify_payload.js';

const t = (key: string) => `__${key}__`;

type Catalog = Record<string, { message: string }>;
const readCatalog = (locale: string): Catalog =>
  JSON.parse(
    readFileSync(resolve(__dirname, `../../../../../myrm-agent-extension/_locales/${locale}/messages.json`), 'utf8'),
  ) as Catalog;

describe('resolveClipNotifyPayload', () => {
  it('success uses linked body copy', () => {
    const payload = resolveClipNotifyPayload('success', { openUrl: 'http://x' }, t);
    expect(payload.titleKey).toBe('notifyClipSuccessTitle');
    expect(payload.body).toBe('__notifyClipSuccessBody__');
  });

  it('success_no_origin uses degraded hint', () => {
    const payload = resolveClipNotifyPayload('success_no_origin', {}, t);
    expect(payload.body).toBe('__clipSavedWithoutOrigin__');
  });

  it('duplicate picks NoLink body when openUrl empty', () => {
    const payload = resolveClipNotifyPayload('duplicate', { openUrl: '' }, t);
    expect(payload.body).toBe('__notifyClipDuplicateBodyNoLink__');
  });

  it('duplicate picks linked body when openUrl present', () => {
    const payload = resolveClipNotifyPayload('duplicate', { openUrl: 'http://localhost:3000/settings/wiki' }, t);
    expect(payload.body).toBe('__notifyClipDuplicateBody__');
  });

  it('security picks NoLink body when openUrl empty', () => {
    const payload = resolveClipNotifyPayload('security', {}, t);
    expect(payload.body).toBe('__notifyClipSecurityBodyNoLink__');
  });

  it('error falls back to translate errClipFailed', () => {
    const payload = resolveClipNotifyPayload('error', { errorMessage: '   ' }, t);
    expect(payload.titleKey).toBe('notifyClipErrorTitle');
    expect(payload.body).toBe('__errClipFailed__');
  });

  it('error uses explicit message when provided', () => {
    const payload = resolveClipNotifyPayload('error', { errorMessage: 'network down' }, t);
    expect(payload.body).toBe('network down');
  });
});

describe('shouldStoreClipNotifyDeepLink', () => {
  it('returns false for empty urls', () => {
    expect(shouldStoreClipNotifyDeepLink('')).toBe(false);
    expect(shouldStoreClipNotifyDeepLink('   ')).toBe(false);
  });

  it('returns true for non-empty urls', () => {
    expect(shouldStoreClipNotifyDeepLink('http://localhost:3000/settings/wiki')).toBe(true);
  });
});

const SERVER_REJECT_REASONS = ['empty_body', 'navigation_only'];

describe('resolveClipRejectMessageKey', () => {
  it('maps each rejection reason the server sends to its copy key', () => {
    expect(resolveClipRejectMessageKey('empty_body')).toBe('errClipEmptyBody');
    expect(resolveClipRejectMessageKey('navigation_only')).toBe('errClipNavigationOnly');
  });

  it('returns no key for a reason it does not know, so the caller keeps the server sentence', () => {
    expect(resolveClipRejectMessageKey('a_reason_from_a_newer_server')).toBe('');
    expect(resolveClipRejectMessageKey(undefined)).toBe('');
    expect(resolveClipRejectMessageKey('')).toBe('');
    expect(resolveClipRejectMessageKey('toString')).toBe('');
  });
});

describe.each(['en', 'zh_CN'])('clip rejection copy (%s)', (locale) => {
  const catalog = readCatalog(locale);

  it.each(SERVER_REJECT_REASONS)('%s has copy that names the selection menu item as the user sees it', (reason) => {
    const key = resolveClipRejectMessageKey(reason);
    expect(catalog[key]?.message).toBeTruthy();
    expect(catalog[key].message).toContain(catalog.ctxClipWikiSelection.message);
  });
});
