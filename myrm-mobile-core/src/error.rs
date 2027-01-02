//! Errors crossing the mobile core boundary.

use thiserror::Error;

/// Every failure the core reports to a native host.
///
/// Variants stay machine-readable across UniFFI; `detail` is diagnostic text that may be shown in logs but never
/// carries secrets (pair tokens, session ids and plaintext bodies are excluded by construction).
#[derive(Debug, Clone, PartialEq, Eq, Error, uniffi::Error)]
pub enum CoreError {
    #[error("cryptographic failure: {detail}")]
    Crypto { detail: String },
    #[error("invalid key: {detail}")]
    InvalidKey { detail: String },
    #[error("invalid handshake: {detail}")]
    InvalidHandshake { detail: String },
    #[error("handshake step out of order: {detail}")]
    HandshakeOutOfOrder { detail: String },
    #[error("the handshake is not finished")]
    HandshakeNotFinished,
    #[error("invalid base64: {detail}")]
    InvalidBase64 { detail: String },
    #[error("invalid encrypted envelope: {detail}")]
    InvalidEnvelope { detail: String },
    #[error("frame rejected: {detail}")]
    FrameRejected { detail: String },
    #[error("decryption failed")]
    DecryptionFailed,
    #[error("the session exhausted its frame counters")]
    CounterExhausted,
    #[error("invalid request: {detail}")]
    InvalidRequest { detail: String },
    #[error("invalid header: {detail}")]
    InvalidHeader { detail: String },
    #[error("invalid host profile: {detail}")]
    InvalidProfile { detail: String },
    #[error("invalid pairing link: {detail}")]
    InvalidPairingLink { detail: String },
    #[error("invalid relay landing response: {detail}")]
    InvalidLanding { detail: String },
    #[error("invalid JSON payload: {detail}")]
    InvalidJson { detail: String },
    #[error("invalid response: {detail}")]
    InvalidResponse { detail: String },
    #[error("the host profile has no desktop public key; scan the pairing link again")]
    MissingDesktopKey,
    #[error("no secure session is established; complete the handshake first")]
    MissingSession,
    #[error("the desktop refused the handshake (HTTP {status}): {detail}")]
    HandshakeRejected {
        status: u16,
        detail: String,
        retry_after_seconds: Option<u64>,
    },
    #[error("the desktop requires a newer secure-connection protocol")]
    UpgradeRequired,
    #[error("invalid handshake reply: {detail}")]
    InvalidHandshakeReply { detail: String },
    #[error("the handshake attempt was already completed or failed")]
    HandshakeAlreadyConsumed,
    #[error("this request already has a response")]
    RequestAlreadyOpened,
    #[error("request retry is not allowed: {detail}")]
    RetryNotAllowed { detail: String },
    #[error("this request already used its single session recovery")]
    RetryAlreadyUsed,
    #[error("encrypted requests must not follow redirects (HTTP {status})")]
    RedirectForbidden { status: u16 },
    #[error("the desktop answered with an unsealed body on a secure session")]
    UnsealedResponse,
    #[error("the stream carried an unsealed or malformed event: {detail}")]
    UnsealedEvent { detail: String },
    #[error("the secure event stream already failed: {detail}")]
    StreamFailed { detail: String },
    #[error("event stream buffer exceeds its bounded limit: {detail}")]
    StreamTooLarge { detail: String },
    #[error("relay wire protocol error: {detail}")]
    RelayProtocol { detail: String },
    #[error("internal state error: {detail}")]
    Internal { detail: String },
}

pub(crate) fn internal(detail: impl Into<String>) -> CoreError {
    CoreError::Internal {
        detail: detail.into(),
    }
}
