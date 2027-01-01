//! Host-facing client state machine, DTOs and retry policy.

pub mod core;
pub mod dto;
pub mod objects;
pub mod retry;

pub use dto::{
    parse_mobile_sessions_response, parse_tool_approval_event, parse_turn_state_response,
    ActiveSessionDto, DisplayMode, MobileHubSessionsDto, RecentSessionDto, SessionStateDto,
    TimeoutBehavior, ToolApprovalRequestDto, TurnStateDto,
};
pub use objects::{EventStreamDecoder, HandshakeAttempt, MobileClient, PreparedRequest};
pub use retry::{is_write_method, retry_decision, RetryDecision, RetryFailureKind};
