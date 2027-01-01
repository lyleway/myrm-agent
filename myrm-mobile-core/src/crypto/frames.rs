//! Transport frames: `LE64(counter) || ChaCha20-Poly1305(counter, ad, plaintext)`.
//!
//! The associated data binds a frame to its kind, method and decoded path so an intermediary can neither replay it
//! (counter) nor aim it at another endpoint or message kind (context). Query strings are deliberately excluded.

use std::sync::Mutex;

use zeroize::Zeroize;

use crate::crypto::noise::{aead_open, aead_seal, COUNTER_LIMIT, KEY_BYTES, TAG_BYTES};
use crate::crypto::replay::{ReplayWindow, REPLAY_WINDOW_SIZE};
use crate::error::{internal, CoreError};

pub const FRAME_VERSION: u8 = 2;
const COUNTER_BYTES: usize = 8;
const CONTEXT_TAG: &[u8] = b"myrm-e2ee/2";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FrameKind {
    Body,
    Pair,
    Json,
    Event,
}

impl FrameKind {
    pub fn as_str(self) -> &'static str {
        match self {
            FrameKind::Body => "body",
            FrameKind::Pair => "pair",
            FrameKind::Json => "json",
            FrameKind::Event => "event",
        }
    }
}

/// The request a frame belongs to: method and percent-decoded path as the desktop router sees them.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FrameContext {
    pub method: String,
    pub path: String,
}

impl FrameContext {
    pub fn associated_data(&self, kind: FrameKind) -> Vec<u8> {
        let mut ad =
            Vec::with_capacity(CONTEXT_TAG.len() + 3 + self.method.len() + self.path.len());
        ad.extend_from_slice(CONTEXT_TAG);
        ad.push(0);
        ad.extend_from_slice(kind.as_str().as_bytes());
        ad.push(0);
        ad.extend_from_slice(self.method.to_ascii_uppercase().as_bytes());
        ad.push(0);
        ad.extend_from_slice(self.path.as_bytes());
        ad
    }
}

struct SenderState {
    key: [u8; KEY_BYTES],
    next: u64,
}

impl Drop for SenderState {
    fn drop(&mut self) {
        self.key.zeroize();
    }
}

/// Seals the frames of one direction, each under the next counter.
pub struct FrameSender {
    state: Mutex<SenderState>,
}

impl FrameSender {
    pub fn new(key: [u8; KEY_BYTES]) -> Self {
        Self {
            state: Mutex::new(SenderState { key, next: 0 }),
        }
    }

    pub fn seal(&self, plaintext: &[u8], ad: &[u8]) -> Result<Vec<u8>, CoreError> {
        let mut guard = self
            .state
            .lock()
            .map_err(|_| internal("frame sender lock poisoned"))?;
        if guard.next >= COUNTER_LIMIT {
            return Err(CoreError::CounterExhausted);
        }
        let counter = guard.next;
        let encrypted = aead_seal(&guard.key, counter, ad, plaintext)?;
        guard.next += 1;
        drop(guard);
        let mut frame = Vec::with_capacity(COUNTER_BYTES + encrypted.len());
        frame.extend_from_slice(&counter.to_le_bytes());
        frame.extend_from_slice(&encrypted);
        Ok(frame)
    }

    #[cfg(test)]
    pub(crate) fn exhaust_for_test(&self) {
        if let Ok(mut guard) = self.state.lock() {
            guard.next = COUNTER_LIMIT;
        }
    }
}

struct ReceiverState {
    key: [u8; KEY_BYTES],
    window: ReplayWindow,
}

impl Drop for ReceiverState {
    fn drop(&mut self) {
        self.key.zeroize();
    }
}

/// Opens the frames of one direction, once each.
///
/// The receiver mutex is held from the window check through authentication and commit so concurrent callers can
/// never both accept one counter.
pub struct FrameReceiver {
    state: Mutex<ReceiverState>,
}

impl FrameReceiver {
    pub fn new(key: [u8; KEY_BYTES], window_size: usize) -> Result<Self, CoreError> {
        Ok(Self {
            state: Mutex::new(ReceiverState {
                key,
                window: ReplayWindow::new(window_size)?,
            }),
        })
    }

    pub fn with_default_window(key: [u8; KEY_BYTES]) -> Result<Self, CoreError> {
        Self::new(key, REPLAY_WINDOW_SIZE)
    }

    pub fn open(&self, frame: &[u8], ad: &[u8]) -> Result<Vec<u8>, CoreError> {
        if frame.len() < COUNTER_BYTES + TAG_BYTES {
            return Err(CoreError::FrameRejected {
                detail: "Frame too short".to_string(),
            });
        }
        let mut counter_bytes = [0u8; COUNTER_BYTES];
        counter_bytes.copy_from_slice(&frame[..COUNTER_BYTES]);
        let counter = u64::from_le_bytes(counter_bytes);
        let mut guard = self
            .state
            .lock()
            .map_err(|_| internal("frame receiver lock poisoned"))?;
        if !guard.window.accepts(counter) {
            return Err(CoreError::FrameRejected {
                detail: "Frame counter rejected".to_string(),
            });
        }
        let plaintext = aead_open(&guard.key, counter, ad, &frame[COUNTER_BYTES..])?;
        guard.window.commit(counter);
        Ok(plaintext)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sender_that_ran_out_of_counters_stops() {
        let sender = FrameSender::new([7u8; KEY_BYTES]);
        sender.exhaust_for_test();
        assert_eq!(sender.seal(b"x", b""), Err(CoreError::CounterExhausted));
    }
}
