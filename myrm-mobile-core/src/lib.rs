//! Shared Rust protocol core for Myrm's native iOS and Android clients.
//!
//! Exposes Noise NK handshakes, counter-numbered E2EE frames, sealed HTTP/SSE conversations, pairing-link and relay
//! landing handling, host-injected credential storage and read/write retry policy through UniFFI.

pub mod app_manifest;
pub mod approval;
pub mod client;
pub mod crypto;
pub mod error;
pub mod pairing;
pub mod protocol;
pub mod relay;

uniffi::setup_scaffolding!();

pub use app_manifest::{build_app_manifest_json, build_app_manifest_json_str};
pub use approval::edit::{build_approval_edit_payload, ApprovalEditOutcome};
pub use client::dto::{parse_mobile_sessions_response_str, parse_turn_state_response_str};
pub use client::retry::retry_decision_for;
pub use client::{
    attachment_max_bytes, parse_artifacts_event, parse_file_diff_event, parse_mobile_push_payload,
    parse_mobile_sessions_response, parse_tool_approval_event, parse_turn_state_response,
    parse_voice_ticket_response, retry_decision, ActiveSessionDto, ArtifactDto, ArtifactsEventDto,
    CloudClient, DisplayMode, EventStreamDecoder, FileDiffDto, HandshakeAttempt, HandshakeTicket,
    MobileClient, MobileHubSessionsDto, MobilePushPayloadDto, MobilePushType, PreparedRequest,
    RecentSessionDto, RetryDecision, RetryFailureKind, SessionStateDto, TimeoutBehavior,
    ToolApprovalBatchDto, ToolApprovalItemDto, TurnStateDto, MAX_ATTACHMENT_BYTES,
};
pub use error::CoreError;
pub use pairing::{
    encode_desktop_public_key, parse_pair_token_claims, parse_pairing_link, CloudHostProfile,
    CredentialStore, HostProfile, MobileChannel, PairTokenClaimsDto, PairingLinkInfo,
    RegisteredProject, RelayLandingResult, CLOUD_API_PREFIX,
};
