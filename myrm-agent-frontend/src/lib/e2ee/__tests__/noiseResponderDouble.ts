import { chacha20poly1305 } from '@noble/ciphers/chacha.js';
import { hmac } from '@noble/hashes/hmac.js';
import { sha256 } from '@noble/hashes/sha2.js';
import { randomBytes as nobleRandomBytes, x25519PublicKey, x25519SharedSecret } from '@/lib/e2ee/curve';
import { concatBytes, type TransportKeys } from '../noise';

const PROTOCOL_NAME = new TextEncoder().encode('Noise_NK_25519_ChaChaPoly_SHA256');
const EMPTY = new Uint8Array(0);

function hkdf2(chainingKey: Uint8Array, input: Uint8Array): [Uint8Array, Uint8Array] {
  const tempKey = hmac(sha256, chainingKey, input);
  const out1 = hmac(sha256, tempKey, Uint8Array.of(1));
  return [out1, hmac(sha256, tempKey, concatBytes(out1, Uint8Array.of(2)))];
}

function nonceOf(counter: number): Uint8Array {
  const nonce = new Uint8Array(12);
  new DataView(nonce.buffer).setUint32(4, counter, true);
  return nonce;
}

/**
 * The desktop's half of `Noise_NK`, written on its own (not derived from `NoiseInitiator`) so that tests can run
 * a real handshake against it. It is pinned to the official vector by `noise.test.ts`, which is what makes it a
 * fair stand-in for the Python daemon.
 */
export class NoiseResponderDouble {
  private chainingKey: Uint8Array;
  private hash: Uint8Array;
  private cipherKey: Uint8Array | null = null;
  private counter = 0;
  private remoteEphemeral: Uint8Array | null = null;
  private readonly ephemeralSecret: Uint8Array;

  constructor(
    prologue: Uint8Array,
    private readonly staticSecret: Uint8Array,
    ephemeralSecret?: Uint8Array,
  ) {
    this.ephemeralSecret = ephemeralSecret ?? nobleRandomBytes(32);
    this.hash = PROTOCOL_NAME.slice();
    this.chainingKey = this.hash.slice();
    this.mixHash(prologue);
    this.mixHash(x25519PublicKey(staticSecret));
  }

  get handshakeHash(): Uint8Array {
    return this.hash.slice();
  }

  /** Message 1; returns the initiator's payload. Throws when the message does not authenticate. */
  readMessage(message: Uint8Array): Uint8Array {
    const remoteEphemeral = message.slice(0, 32);
    this.remoteEphemeral = remoteEphemeral;
    this.mixHash(remoteEphemeral);
    this.mixKey(x25519SharedSecret(this.staticSecret, remoteEphemeral));
    const ciphertext = message.slice(32);
    const plaintext = chacha20poly1305(this.requireKey(), nonceOf(this.counter), this.hash).decrypt(ciphertext);
    this.counter += 1;
    this.mixHash(ciphertext);
    return plaintext;
  }

  /** Message 2 with the given payload. */
  writeMessage(payload: Uint8Array): Uint8Array {
    if (!this.remoteEphemeral) {
      throw new Error('read the first message first');
    }
    const ephemeralPublic = x25519PublicKey(this.ephemeralSecret);
    this.mixHash(ephemeralPublic);
    this.mixKey(x25519SharedSecret(this.ephemeralSecret, this.remoteEphemeral));
    const ciphertext = chacha20poly1305(this.requireKey(), nonceOf(this.counter), this.hash).encrypt(payload);
    this.counter += 1;
    this.mixHash(ciphertext);
    return concatBytes(ephemeralPublic, ciphertext);
  }

  split(): TransportKeys {
    const [initiatorToResponder, responderToInitiator] = hkdf2(this.chainingKey, EMPTY);
    return { initiatorToResponder, responderToInitiator };
  }

  private requireKey(): Uint8Array {
    if (!this.cipherKey) {
      throw new Error('no cipher key yet');
    }
    return this.cipherKey;
  }

  private mixHash(data: Uint8Array): void {
    this.hash = sha256(concatBytes(this.hash, data));
  }

  private mixKey(input: Uint8Array): void {
    const [chainingKey, cipherKey] = hkdf2(this.chainingKey, input);
    this.chainingKey = chainingKey;
    this.cipherKey = cipherKey;
    this.counter = 0;
  }
}
