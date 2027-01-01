//! One secure session: frame directions plus the `{"v":2,"c":"..."}` envelope.

use std::sync::Arc;

use serde::Serialize;
use serde_json::Value;

use crate::crypto::encoding::{b64url_decode, b64url_encode};
use crate::crypto::frames::{FrameContext, FrameKind, FrameReceiver, FrameSender, FRAME_VERSION};
use crate::crypto::noise::TransportKeys;
use crate::crypto::replay::REPLAY_WINDOW_SIZE;
use crate::error::{internal, CoreError};

#[derive(Serialize)]
struct Envelope<'a> {
    v: u8,
    c: &'a str,
}

struct SessionInner {
    session_id: String,
    server_public_key: Option<[u8; 32]>,
    sender: FrameSender,
    receiver: FrameReceiver,
}

/// A Noise session's transport state. Clones share the same counters and replay windows.
#[derive(Clone)]
pub struct E2EESession {
    inner: Arc<SessionInner>,
}

impl E2EESession {
    pub fn new(
        session_id: String,
        server_public_key: Option<[u8; 32]>,
        keys: TransportKeys,
    ) -> Result<Self, CoreError> {
        let sender = FrameSender::new(keys.initiator_to_responder);
        let receiver = FrameReceiver::new(keys.responder_to_initiator, REPLAY_WINDOW_SIZE)?;
        Ok(Self {
            inner: Arc::new(SessionInner {
                session_id,
                server_public_key,
                sender,
                receiver,
            }),
        })
    }

    pub fn session_id(&self) -> &str {
        &self.inner.session_id
    }

    pub fn server_public_key(&self) -> Option<[u8; 32]> {
        self.inner.server_public_key
    }

    pub fn seal(
        &self,
        kind: FrameKind,
        context: &FrameContext,
        plaintext: &[u8],
    ) -> Result<String, CoreError> {
        let frame = self
            .inner
            .sender
            .seal(plaintext, &context.associated_data(kind))?;
        Ok(b64url_encode(&frame))
    }

    pub fn open(
        &self,
        kind: FrameKind,
        context: &FrameContext,
        wire: &str,
    ) -> Result<Vec<u8>, CoreError> {
        let frame = b64url_decode(wire)?;
        self.inner
            .receiver
            .open(&frame, &context.associated_data(kind))
    }

    pub fn seal_envelope(
        &self,
        kind: FrameKind,
        context: &FrameContext,
        plaintext: &[u8],
    ) -> Result<String, CoreError> {
        let frame = self.seal(kind, context, plaintext)?;
        let envelope = Envelope {
            v: FRAME_VERSION,
            c: &frame,
        };
        serde_json::to_string(&envelope).map_err(|err| internal(err.to_string()))
    }
}

/// Extract the frame text from a `{"v":2,"c":"<frame>"}` envelope; any other shape or version is refused.
pub fn parse_envelope(raw: &str) -> Result<String, CoreError> {
    let parsed: Value = serde_json::from_str(raw).map_err(|_| CoreError::InvalidEnvelope {
        detail: "Invalid encrypted JSON body".to_string(),
    })?;
    let object = parsed
        .as_object()
        .ok_or_else(|| CoreError::InvalidEnvelope {
            detail: "Invalid encrypted JSON body".to_string(),
        })?;
    let version_ok = object
        .get("v")
        .map(|value| {
            value.as_u64() == Some(u64::from(FRAME_VERSION))
                || value.as_f64() == Some(f64::from(FRAME_VERSION))
        })
        .unwrap_or(false);
    if !version_ok {
        return Err(CoreError::InvalidEnvelope {
            detail: "Unsupported encrypted body version".to_string(),
        });
    }
    let frame = object
        .get("c")
        .and_then(Value::as_str)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| CoreError::InvalidEnvelope {
            detail: "Missing encrypted payload".to_string(),
        })?;
    Ok(frame.to_string())
}
