//! Host-facing client state machine, DTOs and retry policy.

pub mod approval_dto;
pub mod core;
pub mod dto;
pub mod objects;
pub mod requests;
pub mod retry;

pub use approval_dto::{
    parse_tool_approval_event, DisplayMode, TimeoutBehavior, ToolApprovalBatchDto,
    ToolApprovalItemDto,
};
pub use dto::{
    parse_mobile_sessions_response, parse_turn_state_response, ActiveSessionDto,
    MobileHubSessionsDto, RecentSessionDto, SessionStateDto, TurnStateDto,
};
pub use objects::{
    EventStreamDecoder, HandshakeAttempt, HandshakeTicket, MobileClient, PreparedRequest,
};
pub use retry::{retry_decision, RetryDecision, RetryFailureKind};

pub use crate::protocol::constants::is_write_method;
