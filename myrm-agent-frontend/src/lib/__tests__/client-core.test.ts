import { describe, expect, it } from 'vitest';
import {
  ENTRY_URL_ERROR_MESSAGES,
  buildPushChannelSpec,
  checkEntryUrl,
  extractDeepLinkTarget,
  isExpoPushToken,
  normalizeExpoProjectId,
  parsePairingFragment,
  resolveInitialEntry,
} from '@shared/client-core';

describe('shared client core entry URLs', () => {
  it('accepts a LAN desktop URL and preserves its path and pairing fragment', () => {
    const url = 'http://192.168.1.20:25808/d/device-1/mobile#pair=PAIR&e2ee=KEY';
    expect(checkEntryUrl(url, { allowLoopback: false })).toEqual({
      ok: true,
      url,
      origin: 'http://192.168.1.20:25808',
      host: '192.168.1.20',
      scheme: 'http',
      isLoopback: false,
    });
  });

  it('accepts the HTTPS tunnel and relay pairing links a phone can reach', () => {
    expect(checkEntryUrl('https://demo.trycloudflare.com/mobile#pair=P', { allowLoopback: false }).ok).toBe(true);
  });

  it('rejects a loopback address when the page must be reachable from another device', () => {
    expect(checkEntryUrl('http://127.0.0.1:5173', { allowLoopback: false })).toEqual({ ok: false, error: 'loopback_host' });
    expect(checkEntryUrl('http://[::1]:5173', { allowLoopback: false })).toEqual({ ok: false, error: 'loopback_host' });
  });

  it.each([
    ['', 'empty'],
    ['ftp://example.com', 'unsupported_scheme'],
    ['https://user:pass@example.com', 'credentials_not_allowed'],
    ['http://example.com:99999', 'invalid_port'],
    ['not a url', 'invalid_url'],
  ] as const)('reports %j as %s', (url, error) => {
    expect(checkEntryUrl(url)).toEqual({ ok: false, error });
    expect(ENTRY_URL_ERROR_MESSAGES[error]).toBeTruthy();
  });

  it('extracts the encoded target from a native myrmagent:// open link', () => {
    expect(extractDeepLinkTarget('myrmagent://open?url=https%3A%2F%2Frelay.example.com%2Fm%23pair%3DP')).toBe(
      'https://relay.example.com/m#pair=P',
    );
    expect(extractDeepLinkTarget('https://relay.example.com/m')).toBeNull();
  });

  it('prefers a valid incoming link over the stored one and falls back to a stored reachable URL', () => {
    const incoming = resolveInitialEntry('http://192.168.1.20:5173', 'https://relay.example.com/m#pair=P');
    const stored = resolveInitialEntry('https://relay.example.com/m', 'http://127.0.0.1:5173');
    expect(incoming?.ok && incoming.url).toBe('https://relay.example.com/m#pair=P');
    expect(stored?.ok && stored.url).toBe('https://relay.example.com/m');
    expect(resolveInitialEntry('http://127.0.0.1:5173', null)).toBeNull();
  });

  it('reads the public pairing fragment keys without touching the URL', () => {
    expect(parsePairingFragment('https://relay.example.com/m#pair=P&e2ee=K&device=D')).toEqual({
      pairToken: 'P',
      e2eeKey: 'K',
      desktopId: 'D',
    });
    expect(parsePairingFragment('https://relay.example.com/m')).toEqual({
      pairToken: null,
      e2eeKey: null,
      desktopId: null,
    });
  });
});

describe('shared push channel core', () => {
  it('builds the Android notification channel contract', () => {
    const channel = buildPushChannelSpec();
    expect(channel.id).toBe('myrm-default');
    expect(channel.name).toBe('MyrmAgent');
    expect(channel.importance).toBe('max');
    expect(channel.vibrationPattern.length).toBeGreaterThan(0);
  });

  it('validates EAS project ids and Expo push tokens', () => {
    expect(normalizeExpoProjectId('AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE')).toBe(
      'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
    );
    expect(normalizeExpoProjectId('not-a-project')).toBeNull();
    expect(isExpoPushToken('ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]')).toBe(true);
    expect(isExpoPushToken('ExpoPushToken[abc12345-XYZ_9876543210]')).toBe(true);
    expect(isExpoPushToken('nope')).toBe(false);
  });
});
