//! Noise_NK_25519_ChaChaPoly_SHA256 primitives: AEAD, X25519, HKDF and protocol constants.
//!
//! The handshake state machine lives in `handshake.rs`; this module holds the pure cipher and key-agreement
//! primitives so the handshake and transport frame layers share one implementation.

use std::fmt;

use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{ChaCha20Poly1305, Key, Nonce};
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};
use x25519_dalek::{PublicKey, StaticSecret};
use zeroize::Zeroize;

use crate::error::CoreError;

pub const PROTOCOL_NAME: &[u8] = b"Noise_NK_25519_ChaChaPoly_SHA256";
pub const KEY_BYTES: usize = 32;
pub const TAG_BYTES: usize = 16;
pub const MAX_MESSAGE_BYTES: usize = 65_535;
pub const COUNTER_LIMIT: u64 = 1 << 53;

type HmacSha256 = Hmac<Sha256>;

/// The keys of a finished handshake, by direction of travel. Redacted in Debug output and zeroized on drop.
#[derive(Clone, PartialEq, Eq)]
pub struct TransportKeys {
    pub initiator_to_responder: [u8; KEY_BYTES],
    pub responder_to_initiator: [u8; KEY_BYTES],
}

impl fmt::Debug for TransportKeys {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("TransportKeys")
            .field("initiator_to_responder", &"[REDACTED]")
            .field("responder_to_initiator", &"[REDACTED]")
            .finish()
    }
}

impl Drop for TransportKeys {
    fn drop(&mut self) {
        self.initiator_to_responder.zeroize();
        self.responder_to_initiator.zeroize();
    }
}

pub fn generate_secret() -> Result<[u8; KEY_BYTES], CoreError> {
    let mut secret = [0u8; KEY_BYTES];
    getrandom::getrandom(&mut secret).map_err(|err| CoreError::Crypto {
        detail: format!("random source failed: {err}"),
    })?;
    Ok(secret)
}

pub fn derive_public(secret: &[u8]) -> Result<[u8; KEY_BYTES], CoreError> {
    let secret = as_key(secret)?;
    Ok(*PublicKey::from(&StaticSecret::from(secret)).as_bytes())
}

/// Generate a fresh X25519 key pair as `(public_key, secret_key)`.
pub fn generate_keypair() -> Result<([u8; KEY_BYTES], [u8; KEY_BYTES]), CoreError> {
    let secret = generate_secret()?;
    let public = derive_public(&secret)?;
    Ok((public, secret))
}

pub fn aead_seal(
    key: &[u8; KEY_BYTES],
    counter: u64,
    ad: &[u8],
    plaintext: &[u8],
) -> Result<Vec<u8>, CoreError> {
    let nonce = nonce_of(counter)?;
    let cipher = ChaCha20Poly1305::new(Key::from_slice(key));
    cipher
        .encrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: plaintext,
                aad: ad,
            },
        )
        .map_err(|_| CoreError::Crypto {
            detail: "AEAD seal failed".to_string(),
        })
}

pub fn aead_open(
    key: &[u8; KEY_BYTES],
    counter: u64,
    ad: &[u8],
    ciphertext: &[u8],
) -> Result<Vec<u8>, CoreError> {
    let nonce = nonce_of(counter)?;
    let cipher = ChaCha20Poly1305::new(Key::from_slice(key));
    cipher
        .decrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: ciphertext,
                aad: ad,
            },
        )
        .map_err(|_| CoreError::DecryptionFailed)
}

fn nonce_of(counter: u64) -> Result<[u8; 12], CoreError> {
    if counter >= COUNTER_LIMIT {
        return Err(CoreError::Crypto {
            detail: "Counter out of range".to_string(),
        });
    }
    let mut nonce = [0u8; 12];
    nonce[4..].copy_from_slice(&counter.to_le_bytes());
    Ok(nonce)
}

pub(crate) fn as_key(bytes: &[u8]) -> Result<[u8; KEY_BYTES], CoreError> {
    let key: [u8; KEY_BYTES] = bytes.try_into().map_err(|_| CoreError::InvalidKey {
        detail: "key material must be 32 bytes".to_string(),
    })?;
    Ok(key)
}

pub(crate) fn dh(
    secret: &[u8; KEY_BYTES],
    public: &[u8; KEY_BYTES],
) -> Result<[u8; KEY_BYTES], CoreError> {
    let secret = StaticSecret::from(*secret);
    let public = PublicKey::from(*public);
    let shared = secret.diffie_hellman(&public);
    if shared.as_bytes().iter().all(|&byte| byte == 0) || !shared.was_contributory() {
        return Err(CoreError::InvalidKey {
            detail: "Invalid public key".to_string(),
        });
    }
    Ok(*shared.as_bytes())
}

fn hmac_sha256(key: &[u8], data: &[u8]) -> Result<[u8; 32], CoreError> {
    let mut mac = <HmacSha256 as Mac>::new_from_slice(key).map_err(|_| CoreError::Crypto {
        detail: "HMAC key invalid".to_string(),
    })?;
    mac.update(data);
    let output = mac.finalize().into_bytes();
    let mut result = [0u8; 32];
    result.copy_from_slice(&output);
    Ok(result)
}

pub(crate) fn hkdf2(
    chaining_key: &[u8; 32],
    material: &[u8],
) -> Result<([u8; 32], [u8; 32]), CoreError> {
    let temp_key = hmac_sha256(chaining_key, material)?;
    let first = hmac_sha256(&temp_key, &[1])?;
    let mut second_input = Vec::with_capacity(33);
    second_input.extend_from_slice(&first);
    second_input.push(2);
    let second = hmac_sha256(&temp_key, &second_input)?;
    Ok((first, second))
}

pub(crate) fn sha256_concat(left: &[u8], right: &[u8]) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(left);
    hasher.update(right);
    let output = hasher.finalize();
    let mut result = [0u8; 32];
    result.copy_from_slice(&output);
    result
}
