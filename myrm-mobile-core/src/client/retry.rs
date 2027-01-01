//! Retry policy separating idempotent reads from writes and exact session loss from ordinary conflicts.

use crate::protocol::constants::{is_body_method, is_safe_read_method};

#[derive(Debug, Clone, Copy, PartialEq, Eq, uniffi::Enum)]
pub enum RetryFailureKind {
    /// Plain 409 whose JSON body code is exactly `e2ee_session_unknown` (the handler never ran).
    SessionUnknown,
    /// Any other 409: an ordinary conflict written by a handler, never safe to replay automatically.
    OrdinaryConflict,
    Timeout,
    Disconnected,
    ServerError,
    /// Handshake or request answered 426 `e2ee_upgrade_required`; the user must reload/upgrade the app.
    UpgradeRequired,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct RetryDecision {
    pub allowed: bool,
    pub requires_rehandshake: bool,
    pub max_attempts: u32,
    pub reason: String,
}

/// Pure retry policy. Writes (approval decisions, sending messages, switching Cron) are never auto-resent after a
/// timeout, a dropped connection, a 5xx or an ordinary 409; only a safe read may be retried on those failures.
/// The single exception is the exact `e2ee_session_unknown` 409, which the middleware returns before any handler
/// runs: it may be re-handshaken and sent once more.
#[uniffi::export]
pub fn retry_decision(method: String, failure: RetryFailureKind) -> RetryDecision {
    retry_decision_for(&method, failure)
}

pub fn retry_decision_for(method: &str, failure: RetryFailureKind) -> RetryDecision {
    let method = method.trim().to_ascii_uppercase();
    match failure {
        RetryFailureKind::SessionUnknown => RetryDecision {
            allowed: true,
            requires_rehandshake: true,
            max_attempts: 1,
            reason: "e2ee_session_unknown: re-handshake and resend once".to_string(),
        },
        RetryFailureKind::OrdinaryConflict => RetryDecision {
            allowed: false,
            requires_rehandshake: false,
            max_attempts: 0,
            reason: "ordinary 409 is never retried automatically".to_string(),
        },
        RetryFailureKind::UpgradeRequired => RetryDecision {
            allowed: false,
            requires_rehandshake: false,
            max_attempts: 0,
            reason: "protocol upgrade required; reload the app".to_string(),
        },
        RetryFailureKind::Timeout
        | RetryFailureKind::Disconnected
        | RetryFailureKind::ServerError => {
            if is_safe_read_method(&method) {
                RetryDecision {
                    allowed: true,
                    requires_rehandshake: false,
                    max_attempts: 1,
                    reason: "idempotent read may be retried by the host".to_string(),
                }
            } else {
                RetryDecision {
                    allowed: false,
                    requires_rehandshake: false,
                    max_attempts: 0,
                    reason: "writes are never retried automatically".to_string(),
                }
            }
        }
    }
}

/// Convenience for hosts classifying a transport failure before they have a response.
pub fn is_write_method(method: &str) -> bool {
    is_body_method(method) || !is_safe_read_method(method)
}
