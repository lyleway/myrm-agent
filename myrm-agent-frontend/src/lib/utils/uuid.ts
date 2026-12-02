/**
 * [INPUT]
 * - globalThis.crypto (POS: Web Crypto; `getRandomValues` exists on every page, `randomUUID` only in secure contexts)
 *
 * [OUTPUT]
 * - createUuid: a version 4 UUID
 * - UuidCrypto: the part of `Crypto` that createUuid reads
 *
 * [POS]
 * The one place that asks the browser for a UUID. Browsers expose `crypto.randomUUID` only in secure contexts
 * (https, localhost), and a phone that opens the desktop's LAN address over plain http is neither, so a direct call
 * throws there and takes the page down with it. `getRandomValues` is available everywhere, so the id is built from
 * it. With no Web Crypto at all this throws rather than fall back to `Math.random`: these ids key claims, device
 * rows and approvals, and a guessable one is worse than a loud failure.
 */

export interface UuidCrypto {
  getRandomValues<T extends ArrayBufferView | null>(array: T): T;
  randomUUID?: () => string;
}

export function createUuid(source: UuidCrypto | undefined = globalThis.crypto): string {
  if (typeof source?.randomUUID === 'function') {
    return source.randomUUID();
  }
  if (typeof source?.getRandomValues !== 'function') {
    throw new Error('Web Crypto is unavailable, cannot generate a UUID');
  }
  const bytes = source.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80; // RFC 4122 variant
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
