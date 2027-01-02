//! Host-facing client state machine, DTOs and retry policy.

pub mod ade_dto;
pub mod approval_dto;
pub mod attachments;
pub mod cloud;
pub mod core;
pub mod dto;
pub mod mobile_push;
pub mod objects;
pub mod requests;
pub mod retry;
pub mod voice_ticket;

pub use ade_dto::{
    parse_artifacts_event, parse_file_diff_event, ArtifactDto, ArtifactsEventDto, FileDiffDto,
};
pub use approval_dto::{
    parse_tool_approval_event, DisplayMode, TimeoutBehavior, ToolApprovalBatchDto,
    ToolApprovalItemDto,
};
pub use attachments::{attachment_max_bytes, MAX_ATTACHMENT_BYTES};
pub use cloud::CloudClient;
pub use dto::{
    parse_mobile_sessions_response, parse_turn_state_response, ActiveSessionDto,
    MobileHubSessionsDto, RecentSessionDto, SessionStateDto, TurnStateDto,
};
pub use mobile_push::{parse_mobile_push_payload, MobilePushPayloadDto, MobilePushType};
pub use objects::{
    EventStreamDecoder, HandshakeAttempt, HandshakeTicket, MobileClient, PreparedRequest,
};
pub use retry::{retry_decision, RetryDecision, RetryFailureKind};
pub use voice_ticket::parse_voice_ticket_response;

pub use crate::protocol::constants::is_write_method;
