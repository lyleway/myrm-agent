//! `Noise_NK_25519_ChaChaPoly_SHA256` handshake and AEAD primitives.
//!
//! The construction follows Noise Protocol Framework rev. 34 as published so official vectors apply unchanged:
//! `<- s ... -> e, es ... <- e, ee`, `h = protocol name`, `ck = h`, then prologue and the responder static key.
//! Nonces are four zero bytes followed by the 64-bit little-endian counter; counters stop below 2^53.

use chacha20poly1305::aead::{Aead, KeyInit, Payload};
use chacha20poly1305::{ChaCha20Poly1305, Key, Nonce};
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};
use x25519_dalek::{PublicKey, StaticSecret};

use crate::error::CoreError;

pub const PROTOCOL_NAME: &[u8] = b"Noise_NK_25519_ChaChaPoly_SHA256";
pub const KEY_BYTES: usize = 32;
pub const TAG_BYTES: usize = 16;
pub const MAX_MESSAGE_BYTES: usize = 65_535;
pub const COUNTER_LIMIT: u64 = 1 << 53;

type HmacSha256 = Hmac<Sha256>;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    Initiator,
    Responder,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TransportKeys {
    pub initiator_to_responder: [u8; KEY_BYTES],
    pub responder_to_initiator: [u8; KEY_BYTES],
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

fn as_key(bytes: &[u8]) -> Result<[u8; KEY_BYTES], CoreError> {
    let key: [u8; KEY_BYTES] = bytes.try_into().map_err(|_| CoreError::InvalidKey {
        detail: "key material must be 32 bytes".to_string(),
    })?;
    Ok(key)
}

fn dh(secret: &[u8; KEY_BYTES], public: &[u8; KEY_BYTES]) -> Result<[u8; KEY_BYTES], CoreError> {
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

fn hkdf2(chaining_key: &[u8; 32], material: &[u8]) -> Result<([u8; 32], [u8; 32]), CoreError> {
    let temp_key = hmac_sha256(chaining_key, material)?;
    let first = hmac_sha256(&temp_key, &[1])?;
    let mut second_input = Vec::with_capacity(33);
    second_input.extend_from_slice(&first);
    second_input.push(2);
    let second = hmac_sha256(&temp_key, &second_input)?;
    Ok((first, second))
}

fn sha256_concat(left: &[u8], right: &[u8]) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(left);
    hasher.update(right);
    let output = hasher.finalize();
    let mut result = [0u8; 32];
    result.copy_from_slice(&output);
    result
}

/// One NK handshake. The initiator writes first; the responder reads, writes, and both then `split`.
#[derive(Debug, Clone)]
pub struct Handshake {
    role: Role,
    chaining_key: [u8; 32],
    hash: [u8; 32],
    cipher_key: Option<[u8; 32]>,
    cipher_counter: u64,
    responder_static: [u8; KEY_BYTES],
    static_secret: Option<[u8; KEY_BYTES]>,
    ephemeral_secret: [u8; KEY_BYTES],
    remote_ephemeral: Option<[u8; KEY_BYTES]>,
    step: u8,
}

impl Handshake {
    pub fn initiator(
        prologue: &[u8],
        remote_static: &[u8],
        ephemeral_secret: Option<&[u8]>,
    ) -> Result<Self, CoreError> {
        Self::new(
            Role::Initiator,
            prologue,
            Some(remote_static),
            None,
            ephemeral_secret,
        )
    }

    pub fn responder(
        prologue: &[u8],
        static_secret: &[u8],
        ephemeral_secret: Option<&[u8]>,
    ) -> Result<Self, CoreError> {
        Self::new(
            Role::Responder,
            prologue,
            None,
            Some(static_secret),
            ephemeral_secret,
        )
    }

    fn new(
        role: Role,
        prologue: &[u8],
        remote_static: Option<&[u8]>,
        static_secret: Option<&[u8]>,
        ephemeral_secret: Option<&[u8]>,
    ) -> Result<Self, CoreError> {
        let responder_static = match role {
            Role::Initiator => {
                let key = remote_static.ok_or_else(|| CoreError::InvalidHandshake {
                    detail: "the initiator needs the responder's static public key".to_string(),
                })?;
                as_key(key)?
            }
            Role::Responder => {
                let key = static_secret.ok_or_else(|| CoreError::InvalidHandshake {
                    detail: "the responder needs its static secret key".to_string(),
                })?;
                let secret = as_key(key)?;
                derive_public(&secret)?
            }
        };
        let static_secret = match role {
            Role::Responder => Some(as_key(static_secret.expect("validated above"))?),
            Role::Initiator => None,
        };
        let ephemeral_secret = match ephemeral_secret {
            Some(bytes) => as_key(bytes)?,
            None => generate_secret()?,
        };
        let mut protocol_name = [0u8; 32];
        protocol_name.copy_from_slice(PROTOCOL_NAME);
        let mut handshake = Self {
            role,
            chaining_key: protocol_name,
            hash: protocol_name,
            cipher_key: None,
            cipher_counter: 0,
            responder_static,
            static_secret,
            ephemeral_secret,
            remote_ephemeral: None,
            step: 0,
        };
        handshake.mix_hash(prologue);
        let responder_static = handshake.responder_static;
        handshake.mix_hash(&responder_static);
        Ok(handshake)
    }

    pub fn handshake_hash(&self) -> &[u8; 32] {
        &self.hash
    }

    pub fn finished(&self) -> bool {
        self.step == 2
    }

    /// The next message this role sends, carrying `payload`.
    pub fn write_message(&mut self, payload: &[u8]) -> Result<Vec<u8>, CoreError> {
        let expected = if self.role == Role::Initiator { 0 } else { 1 };
        if self.step != expected {
            return Err(CoreError::HandshakeOutOfOrder {
                detail: "not this role's turn to write".to_string(),
            });
        }
        let ephemeral_public = derive_public(&self.ephemeral_secret)?;
        self.mix_hash(&ephemeral_public);
        if self.role == Role::Initiator {
            let shared = dh(&self.ephemeral_secret, &self.responder_static)?;
            self.mix_key(&shared)?;
        } else {
            let remote = self
                .remote_ephemeral
                .ok_or_else(|| CoreError::InvalidHandshake {
                    detail: "the peer's ephemeral key has not arrived".to_string(),
                })?;
            let shared = dh(&self.ephemeral_secret, &remote)?;
            self.mix_key(&shared)?;
        }
        let encrypted = self.encrypt_and_hash(payload)?;
        if KEY_BYTES + encrypted.len() > MAX_MESSAGE_BYTES {
            return Err(CoreError::InvalidHandshake {
                detail: "Handshake message too long".to_string(),
            });
        }
        let mut message = Vec::with_capacity(KEY_BYTES + encrypted.len());
        message.extend_from_slice(&ephemeral_public);
        message.extend_from_slice(&encrypted);
        self.step += 1;
        Ok(message)
    }

    /// Take the peer's next message and return the payload it carried.
    pub fn read_message(&mut self, message: &[u8]) -> Result<Vec<u8>, CoreError> {
        let expected = if self.role == Role::Initiator { 1 } else { 0 };
        if self.step != expected {
            return Err(CoreError::HandshakeOutOfOrder {
                detail: "not this role's turn to read".to_string(),
            });
        }
        if message.len() < KEY_BYTES + TAG_BYTES || message.len() > MAX_MESSAGE_BYTES {
            return Err(CoreError::InvalidHandshake {
                detail: "Handshake message has an invalid length".to_string(),
            });
        }
        let remote_ephemeral = as_key(&message[..KEY_BYTES])?;
        self.remote_ephemeral = Some(remote_ephemeral);
        self.mix_hash(&remote_ephemeral);
        if self.role == Role::Responder {
            let secret = self
                .static_secret
                .ok_or_else(|| CoreError::InvalidHandshake {
                    detail: "the responder has no static secret".to_string(),
                })?;
            let shared = dh(&secret, &remote_ephemeral)?;
            self.mix_key(&shared)?;
        } else {
            let shared = dh(&self.ephemeral_secret, &remote_ephemeral)?;
            self.mix_key(&shared)?;
        }
        let payload = self.decrypt_and_hash(&message[KEY_BYTES..])?;
        self.step += 1;
        Ok(payload)
    }

    pub fn split(&self) -> Result<TransportKeys, CoreError> {
        if !self.finished() {
            return Err(CoreError::HandshakeNotFinished);
        }
        let (first, second) = hkdf2(&self.chaining_key, &[])?;
        Ok(TransportKeys {
            initiator_to_responder: first,
            responder_to_initiator: second,
        })
    }

    fn mix_hash(&mut self, data: &[u8]) {
        self.hash = sha256_concat(&self.hash, data);
    }

    fn mix_key(&mut self, material: &[u8]) -> Result<(), CoreError> {
        let (chaining_key, cipher_key) = hkdf2(&self.chaining_key, material)?;
        self.chaining_key = chaining_key;
        self.cipher_key = Some(cipher_key);
        self.cipher_counter = 0;
        Ok(())
    }

    fn encrypt_and_hash(&mut self, plaintext: &[u8]) -> Result<Vec<u8>, CoreError> {
        let Some(key) = self.cipher_key else {
            self.mix_hash(plaintext);
            return Ok(plaintext.to_vec());
        };
        let ciphertext = aead_seal(&key, self.cipher_counter, &self.hash, plaintext)?;
        self.cipher_counter += 1;
        self.mix_hash(&ciphertext);
        Ok(ciphertext)
    }

    fn decrypt_and_hash(&mut self, ciphertext: &[u8]) -> Result<Vec<u8>, CoreError> {
        let Some(key) = self.cipher_key else {
            self.mix_hash(ciphertext);
            return Ok(ciphertext.to_vec());
        };
        let plaintext =
            aead_open(&key, self.cipher_counter, &self.hash, ciphertext).map_err(|_| {
                CoreError::InvalidHandshake {
                    detail: "the handshake message does not authenticate".to_string(),
                }
            })?;
        self.cipher_counter += 1;
        self.mix_hash(ciphertext);
        Ok(plaintext)
    }
}
