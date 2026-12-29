/**
 * [INPUT]
 * - Raw user input, pairing links and native deep links (http/https SPA URLs or `myrmagent://open?url=...`).
 *
 * [OUTPUT]
 * - EntryUrlCheck: validated absolute HTTP(S) URL with its origin and loopback classification, or a stable error code.
 * - extractDeepLinkTarget / parsePairingFragment / resolveInitialEntry: how the mobile shell chooses the first page.
 *
 * [POS]
 * Pure shared URL rules for the Expo shell and web entry surfaces. Keeps the pairing fragment untouched (it carries the
 * desktop key and pair token) while ensuring only reachable HTTP(S) pages enter the WebView.
 */

export type EntryUrlError =
  | 'empty'
  | 'invalid_url'
  | 'unsupported_scheme'
  | 'credentials_not_allowed'
  | 'missing_host'
  | 'invalid_port'
  | 'loopback_host';

export interface EntryUrlCheck {
  readonly ok: true;
  readonly url: string;
  readonly origin: string;
  readonly host: string;
  readonly scheme: 'http' | 'https';
  readonly isLoopback: boolean;
}

export interface EntryUrlFailure {
  readonly ok: false;
  readonly error: EntryUrlError;
}

export type EntryUrlResult = EntryUrlCheck | EntryUrlFailure;

export interface PairingFragment {
  readonly pairToken: string | null;
  readonly e2eeKey: string | null;
  readonly desktopId: string | null;
}

const HTTP_URL = /^(https?):\/\/([^/?#\s]+)([^?#\s]*)(\?[^#\s]*)?(#\S*)?$/i;
const SCHEME = /^[a-z][a-z0-9+.-]*:/i;
const CONTROL_OR_SPACE = /[\u0000-\u0020\u007f]/;
const DEEP_LINK_SCHEME = 'myrmagent:';

function isLoopbackHost(host: string): boolean {
  const normalized = host.toLowerCase().replace(/^\[|\]$/g, '');
  return normalized === 'localhost' || normalized === '127.0.0.1' || normalized === '::1';
}

function splitHostAndPort(authority: string): { host: string; port: string | null } | null {
  const bracketed = /^\[([0-9a-fA-F:.]+)\](?::(\d+))?$/.exec(authority);
  if (bracketed?.[1]) {
    return { host: bracketed[1], port: bracketed[2] ?? null };
  }
  const colon = authority.lastIndexOf(':');
  if (colon >= 0) {
    const host = authority.slice(0, colon);
    const port = authority.slice(colon + 1);
    if (!host || !/^\d+$/.test(port)) {
      return null;
    }
    return { host, port };
  }
  return { host: authority, port: null };
}

export function checkEntryUrl(raw: string, options: { allowLoopback?: boolean } = {}): EntryUrlResult {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { ok: false, error: 'empty' };
  }
  if (CONTROL_OR_SPACE.test(trimmed)) {
    return { ok: false, error: 'invalid_url' };
  }
  const match = HTTP_URL.exec(trimmed);
  if (!match) {
    return { ok: false, error: SCHEME.test(trimmed) ? 'unsupported_scheme' : 'invalid_url' };
  }
  if (!match[1] || !match[2]) {
    return { ok: false, error: 'invalid_url' };
  }
  const scheme = match[1].toLowerCase() as 'http' | 'https';
  const authority = match[2];
  if (authority.includes('@')) {
    return { ok: false, error: 'credentials_not_allowed' };
  }
  const parsed = splitHostAndPort(authority);
  if (!parsed || !parsed.host) {
    return { ok: false, error: 'missing_host' };
  }
  if (parsed.port !== null) {
    const port = Number(parsed.port);
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      return { ok: false, error: 'invalid_port' };
    }
  }
  const isLoopback = isLoopbackHost(parsed.host);
  if (isLoopback && options.allowLoopback === false) {
    return { ok: false, error: 'loopback_host' };
  }
  const host = parsed.host.toLowerCase();
  const portSuffix = parsed.port === null ? '' : `:${parsed.port}`;
  const origin = `${scheme}://${host}${portSuffix}`;
  return {
    ok: true,
    url: trimmed,
    origin,
    host,
    scheme,
    isLoopback,
  };
}

/**
 * Returns the encoded HTTP(S) target a `myrmagent://open?url=...` link carries, or null when the input is not a deep
 * link in that shape.
 */
export function extractDeepLinkTarget(incoming: string): string | null {
  const trimmed = incoming.trim();
  if (!trimmed.toLowerCase().startsWith(DEEP_LINK_SCHEME)) {
    return null;
  }
  const queryStart = trimmed.indexOf('?');
  if (queryStart < 0) {
    return null;
  }
  const fragmentStart = trimmed.indexOf('#', queryStart);
  const query = trimmed.slice(queryStart + 1, fragmentStart >= 0 ? fragmentStart : undefined);
  for (const pair of query.split('&')) {
    const [rawKey, rawValue = ''] = pair.split('=', 2);
    if (rawKey !== 'url') {
      continue;
    }
    try {
      return decodeURIComponent(rawValue) || null;
    } catch {
      return null;
    }
  }
  return null;
}

/** Reads only the public pairing parameter names from the fragment; the URL itself stays the source of truth. */
export function parsePairingFragment(url: string): PairingFragment {
  const hashStart = url.indexOf('#');
  if (hashStart < 0) {
    return { pairToken: null, e2eeKey: null, desktopId: null };
  }
  const params = new URLSearchParams(url.slice(hashStart + 1));
  return {
    pairToken: params.get('pair'),
    e2eeKey: params.get('e2ee') ?? params.get('desktop'),
    desktopId: params.get('device') ?? params.get('desktop'),
  };
}

/**
 * Chooses the startup page: an incoming deep link / pairing URL wins over the stored one, provided the URL is
 * reachable HTTP(S) from a phone (a loopback address is rejected as unusable on another device).
 */
export function resolveInitialEntry(storedUrl: string | null | undefined, incomingUrl: string | null | undefined): EntryUrlResult | null {
  const candidates = [incomingUrl, storedUrl];
  for (const candidate of candidates) {
    if (!candidate) {
      continue;
    }
    const trimmed = candidate.trim();
    if (!trimmed) {
      continue;
    }
    const target = trimmed.toLowerCase().startsWith(DEEP_LINK_SCHEME) ? extractDeepLinkTarget(trimmed) : trimmed;
    if (!target) {
      continue;
    }
    const checked = checkEntryUrl(target, { allowLoopback: false });
    if (checked.ok) {
      return checked;
    }
  }
  return null;
}

export const ENTRY_URL_ERROR_MESSAGES: Record<EntryUrlError, string> = {
  empty: 'Enter the desktop pairing link or server address.',
  invalid_url: 'That does not look like a complete web address.',
  unsupported_scheme: 'Only http:// and https:// addresses are supported.',
  credentials_not_allowed: 'Addresses with embedded credentials are not allowed.',
  missing_host: 'The address is missing a host name.',
  invalid_port: 'The port number must be between 1 and 65535.',
  loopback_host: 'A loopback address only works on the computer itself; use a LAN, tunnel or relay link on the phone.',
};
