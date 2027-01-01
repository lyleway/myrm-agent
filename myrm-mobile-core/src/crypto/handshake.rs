//! Noise NK handshake state machine.
//!
//! The construction follows Noise Protocol Framework rev. 34 as published so official vectors apply unchanged:
//! `<- s ... -> e, es ... <- e, ee`, `h = protocol name`, `ck = h`, then prologue and the responder static key.
//! Nonces are four zero bytes followed by the 64-bit little-endian counter; counters stop below 2^53.

use std::fmt;

use zeroize::Zeroize;

use crate::crypto::noise::{
    aead_open, aead_seal, as_key, derive_public, dh, generate_secret, hkdf2, sha256_concat,
    TransportKeys, KEY_BYTES, PROTOCOL_NAME, TAG_BYTES,
};
use crate::error::CoreError;

const MAX_MESSAGE_BYTES: usize = 65_535;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    Initiator,
    Responder,
}

/// One NK handshake. The initiator writes first; the responder reads, writes, and both then `split`.
///
/// Any write/read failure poisons the handshake: later calls are refused rather than continuing from half-mutated
/// hash/chaining/cipher state. Secrets are zeroized on drop and Debug output never prints them.
#[derive(Clone)]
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
    failed: bool,
}

impl fmt::Debug for Handshake {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Handshake")
            .field("role", &self.role)
            .field("finished", &self.finished())
            .field("poisoned", &self.failed)
            .field("chaining_key", &"[REDACTED]")
            .field("cipher_key", &"[REDACTED]")
            .field("static_secret", &"[REDACTED]")
            .field("ephemeral_secret", &"[REDACTED]")
            .finish()
    }
}

impl Drop for Handshake {
    fn drop(&mut self) {
        self.chaining_key.zeroize();
        if let Some(key) = self.cipher_key.as_mut() {
            key.zeroize();
        }
        if let Some(secret) = self.static_secret.as_mut() {
            secret.zeroize();
        }
        self.ephemeral_secret.zeroize();
    }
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
            failed: false,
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

    fn ensure_usable(&self) -> Result<(), CoreError> {
        if self.failed {
            return Err(CoreError::InvalidHandshake {
                detail: "handshake state is poisoned after a previous failure".to_string(),
            });
        }
        Ok(())
    }

    fn poison_on_error<T>(&mut self, result: Result<T, CoreError>) -> Result<T, CoreError> {
        if result.is_err() {
            self.failed = true;
        }
        result
    }

    /// The next message this role sends, carrying `payload`.
    pub fn write_message(&mut self, payload: &[u8]) -> Result<Vec<u8>, CoreError> {
        self.ensure_usable()?;
        let result = self.write_message_inner(payload);
        self.poison_on_error(result)
    }

    fn write_message_inner(&mut self, payload: &[u8]) -> Result<Vec<u8>, CoreError> {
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
        self.ensure_usable()?;
        let result = self.read_message_inner(message);
        self.poison_on_error(result)
    }

    fn read_message_inner(&mut self, message: &[u8]) -> Result<Vec<u8>, CoreError> {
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
