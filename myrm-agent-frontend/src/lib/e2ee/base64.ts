import { E2EECryptoError } from './errors';

/** `String.fromCharCode` takes its arguments from the stack, so long inputs go in slices. */
const SLICE = 0x8000;

/** URL-safe base64 without padding: the form every frame, key and message travels in. */
export function encodeUrlBase64(bytes: Uint8Array): string {
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += SLICE) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + SLICE));
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/** Accepts the URL-safe and the standard alphabet, with or without padding. */
export function decodeUrlBase64(value: string): Uint8Array {
  let binary: string;
  try {
    const padded = value + '='.repeat((4 - (value.length % 4)) % 4);
    binary = atob(padded.replace(/-/g, '+').replace(/_/g, '/'));
  } catch {
    throw new E2EECryptoError('Invalid base64');
  }
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}
