import { chacha20poly1305 } from '@noble/ciphers/chacha.js';
import { hmac } from '@noble/hashes/hmac.js';
import { sha256 } from '@noble/hashes/sha2.js';
import { randomBytes, x25519PublicKey, x25519SharedSecret } from '@/lib/e2ee/curve';
import { E2EECryptoError } from './errors';

/**
 * Initiator side of `Noise_NK_25519_ChaChaPoly_SHA256` (noiseprotocol.org rev 34): the page knows the desktop's
 * static key from the QR code and proves nothing about itself, so the desktop learns no identity of the phone.
 * Pattern: `<- s ... -> e, es ... <- e, ee`. The daemon side (libsodium) is held to the same bytes by the official
 * cacophony vector and `shared/config/e2ee_noise_vectors.json`.
 */
export const KEY_BYTES = 32;
export const TAG_BYTES = 16;
/** A Noise message never exceeds 65535 bytes. */
export const MAX_MESSAGE_BYTES = 65535;
/** Counters are JavaScript numbers; 2^53 is where integers stop being exact. */
export const COUNTER_LIMIT = 2 ** 53;

const PROTOCOL_NAME = new TextEncoder().encode('Noise_NK_25519_ChaChaPoly_SHA256');
const EMPTY = new Uint8Array(0);

export type TransportKeys = {
  initiatorToResponder: Uint8Array;
  responderToInitiator: Uint8Array;
};

export function concatBytes(...parts: Uint8Array[]): Uint8Array {
  const out = new Uint8Array(parts.reduce((total, part) => total + part.length, 0));
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

/** 96-bit IETF nonce: four zero bytes, then the 64-bit little-endian counter (Noise's ChaChaPoly nonce). */
function nonceOf(counter: number): Uint8Array {
  if (!Number.isSafeInteger(counter) || counter < 0) {
    throw new E2EECryptoError('Counter out of range');
  }
  const nonce = new Uint8Array(12);
  const view = new DataView(nonce.buffer);
  view.setUint32(4, counter % 0x1_0000_0000, true);
  view.setUint32(8, Math.floor(counter / 0x1_0000_0000), true);
  return nonce;
}

export function aeadSeal(key: Uint8Array, counter: number, ad: Uint8Array, plaintext: Uint8Array): Uint8Array {
  return chacha20poly1305(key, nonceOf(counter), ad).encrypt(plaintext);
}

export function aeadOpen(key: Uint8Array, counter: number, ad: Uint8Array, ciphertext: Uint8Array): Uint8Array {
  try {
    return chacha20poly1305(key, nonceOf(counter), ad).decrypt(ciphertext);
  } catch (error) {
    if (error instanceof E2EECryptoError) {
      throw error;
    }
    throw new E2EECryptoError('Decryption failed');
  }
}

/** X25519; an all-zero result means the peer sent a low-order point, which Noise forbids continuing with. */
function dh(secret: Uint8Array, publicKey: Uint8Array): Uint8Array {
  let shared: Uint8Array;
  try {
    shared = x25519SharedSecret(secret, publicKey);
  } catch {
    throw new E2EECryptoError('Invalid public key');
  }
  if (shared.every((byte) => byte === 0)) {
    throw new E2EECryptoError('Invalid public key');
  }
  return shared;
}

/** Noise HKDF with two outputs (rev 34 section 4.3). */
function hkdf2(chainingKey: Uint8Array, input: Uint8Array): [Uint8Array, Uint8Array] {
  const tempKey = hmac(sha256, chainingKey, input);
  const out1 = hmac(sha256, tempKey, Uint8Array.of(1));
  const out2 = hmac(sha256, tempKey, concatBytes(out1, Uint8Array.of(2)));
  return [out1, out2];
}

export type NoiseInitiatorOptions = {
  prologue: Uint8Array;
  responderStatic: Uint8Array;
  /** Only for reproducing known vectors; a real handshake draws a fresh key every time. */
  ephemeralSecret?: Uint8Array;
};

export class NoiseInitiator {
  private chainingKey: Uint8Array;
  private hash: Uint8Array;
  private cipherKey: Uint8Array | null = null;
  private cipherCounter = 0;
  private readonly responderStatic: Uint8Array;
  private readonly ephemeralSecret: Uint8Array;
  private sent = false;
  private received = false;

  constructor({ prologue, responderStatic, ephemeralSecret }: NoiseInitiatorOptions) {
    if (responderStatic.length !== KEY_BYTES) {
      throw new E2EECryptoError('Invalid public key');
    }
    this.responderStatic = responderStatic;
    this.ephemeralSecret = ephemeralSecret ?? randomBytes(KEY_BYTES);
    // The protocol name is exactly one hash block of 32 bytes, so it seeds the hash as is (rev 34 section 5.2).
    this.hash = PROTOCOL_NAME.slice();
    this.chainingKey = this.hash.slice();
    this.mixHash(prologue);
    // NK: the responder's static key is a pre-message the initiator already knows.
    this.mixHash(responderStatic);
  }

  /** The transcript hash; binds anything layered on top of the handshake to it. */
  get handshakeHash(): Uint8Array {
    return this.hash.slice();
  }

  /** Message 1: `e, es`. */
  writeMessage(payload: Uint8Array = EMPTY): Uint8Array {
    if (this.sent) {
      throw new E2EECryptoError('Handshake message out of order');
    }
    const ephemeralPublic = x25519PublicKey(this.ephemeralSecret);
    this.mixHash(ephemeralPublic);
    this.mixKey(dh(this.ephemeralSecret, this.responderStatic));
    const body = this.encryptAndHash(payload);
    this.sent = true;
    const message = concatBytes(ephemeralPublic, body);
    if (message.length > MAX_MESSAGE_BYTES) {
      throw new E2EECryptoError('Handshake message too large');
    }
    return message;
  }

  /** Message 2: `e, ee`. Returns the responder's payload, which only the holder of the daemon key could seal. */
  readMessage(message: Uint8Array): Uint8Array {
    if (!this.sent || this.received) {
      throw new E2EECryptoError('Handshake message out of order');
    }
    if (message.length < KEY_BYTES + TAG_BYTES || message.length > MAX_MESSAGE_BYTES) {
      throw new E2EECryptoError('Invalid handshake message');
    }
    const responderEphemeral = message.slice(0, KEY_BYTES);
    this.mixHash(responderEphemeral);
    this.mixKey(dh(this.ephemeralSecret, responderEphemeral));
    const payload = this.decryptAndHash(message.slice(KEY_BYTES));
    this.received = true;
    return payload;
  }

  /** Transport keys once both messages are through; the handshake object is spent afterwards. */
  split(): TransportKeys {
    if (!this.received) {
      throw new E2EECryptoError('Handshake is not finished');
    }
    const [initiatorToResponder, responderToInitiator] = hkdf2(this.chainingKey, EMPTY);
    return { initiatorToResponder, responderToInitiator };
  }

  private mixHash(data: Uint8Array): void {
    this.hash = sha256(concatBytes(this.hash, data));
  }

  private mixKey(input: Uint8Array): void {
    const [chainingKey, cipherKey] = hkdf2(this.chainingKey, input);
    this.chainingKey = chainingKey;
    this.cipherKey = cipherKey;
    this.cipherCounter = 0;
  }

  private encryptAndHash(plaintext: Uint8Array): Uint8Array {
    if (!this.cipherKey) {
      this.mixHash(plaintext);
      return plaintext;
    }
    const ciphertext = aeadSeal(this.cipherKey, this.cipherCounter, this.hash, plaintext);
    this.cipherCounter += 1;
    this.mixHash(ciphertext);
    return ciphertext;
  }

  private decryptAndHash(ciphertext: Uint8Array): Uint8Array {
    if (!this.cipherKey) {
      this.mixHash(ciphertext);
      return ciphertext;
    }
    const plaintext = aeadOpen(this.cipherKey, this.cipherCounter, this.hash, ciphertext);
    this.cipherCounter += 1;
    this.mixHash(ciphertext);
    return plaintext;
  }
}
