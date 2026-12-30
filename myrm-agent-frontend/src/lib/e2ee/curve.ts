/**
 * [INPUT]
 * - @noble/curves/ed25519.js x25519 (POS: X25519 密钥交换)
 * - @noble/hashes/utils.js randomBytes (POS: 安全随机字节)
 *
 * [OUTPUT]
 * - randomBytes / x25519PublicKey / x25519SharedSecret: E2EE 使用的 X25519 与随机数薄封装。
 *
 * [POS]
 * E2EE 前端原语统一走 @noble 纯 JS 实现，不依赖 WebCrypto X25519 的跨 WebView 可用性与 tweetnacl。
 */
import { x25519 } from '@noble/curves/ed25519.js';
import { randomBytes as nobleRandomBytes } from '@noble/hashes/utils.js';

export function randomBytes(length: number): Uint8Array {
  return nobleRandomBytes(length);
}

export function x25519PublicKey(secret: Uint8Array): Uint8Array {
  return x25519.getPublicKey(secret);
}

/** Throws on a low-order peer point; callers convert that to the E2EE public-key error. */
export function x25519SharedSecret(secret: Uint8Array, publicKey: Uint8Array): Uint8Array {
  return x25519.getSharedSecret(secret, publicKey);
}
