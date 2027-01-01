//! E2EE cryptography: encoding, Noise NK handshake, frame state and session envelopes.

pub mod encoding;
pub mod frames;
pub mod handshake;
pub mod noise;
pub mod replay;
pub mod session;

pub use encoding::{b64url_decode, b64url_encode};
pub use frames::{FrameContext, FrameKind, FrameReceiver, FrameSender, FRAME_VERSION};
pub use handshake::{Handshake, Role};
pub use noise::{
    aead_open, aead_seal, derive_public, generate_keypair, generate_secret, TransportKeys,
    COUNTER_LIMIT, KEY_BYTES, MAX_MESSAGE_BYTES, PROTOCOL_NAME, TAG_BYTES,
};
pub use replay::{ReplayWindow, REPLAY_WINDOW_SIZE};
pub use session::{parse_envelope, E2EESession};
