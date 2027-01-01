/**
 * [INPUT]
 * - globalThis.crypto (POS: Web Crypto; `getRandomValues` exists on every page, including plain-http ones)
 *
 * [OUTPUT]
 * - randomHex: `byteLength` random bytes as lowercase hex, two characters per byte
 * - RandomBytesSource: the part of Web Crypto that randomHex reads
 *
 * [POS]
 * The random part of client-side ids. Node's `crypto` module does not exist in the browser: Vite externalizes it and
 * calling `crypto.randomBytes` throws, so the bytes come from Web Crypto, the same source createUuid reads. Like
 * createUuid, it throws when Web Crypto is missing rather than fall back to `Math.random`.
 */

export interface RandomBytesSource {
  getRandomValues(array: Uint8Array): Uint8Array;
}

export function randomHex(byteLength: number, source: RandomBytesSource = globalThis.crypto): string {
  const bytes = source.getRandomValues(new Uint8Array(byteLength));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}
