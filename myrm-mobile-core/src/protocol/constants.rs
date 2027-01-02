//! Wire constants shared with the desktop E2EE protocol.

pub const E2EE_PROTOCOL_VERSION: u8 = 2;
pub const E2EE_PROLOGUE: &[u8] = b"myrm-remote-e2ee/2";
pub const E2EE_ALGORITHM: &str = "Noise_NK_25519_ChaChaPoly_SHA256";
pub const E2EE_HANDSHAKE_PATH: &str = "/api/v1/remote-access/e2ee/handshake";
pub const E2EE_SESSION_HEADER: &str = "X-E2EE-Session";
pub const E2EE_PAIR_HEADER: &str = "X-E2EE-Pair-Token";
pub const E2EE_CONTENT_TYPE: &str = "application/e2ee+json";
pub const E2EE_CONTENT_TYPE_PLAIN: &str = "application/json";
pub const E2EE_SESSION_UNKNOWN_CODE: &str = "e2ee_session_unknown";
pub const E2EE_EVENT_NAME: &str = "e2ee_frame";
pub const E2EE_UPGRADE_DETAIL_CODE: &str = "e2ee_upgrade_required";
pub const VOICE_TICKET_PATH: &str = "/api/v1/remote-access/pairing-token/ws-ticket";
pub const ATTACHMENT_UPLOAD_PATH: &str = "/api/v1/files/upload";
pub const MOBILE_PUSH_REGISTER_PATH: &str = "/api/v1/remote-access/mobile/push/register";
pub const MOBILE_PUSH_UNREGISTER_PATH: &str = "/api/v1/remote-access/mobile/push/unregister";

pub fn is_ok_status(status: u16) -> bool {
    (200..=299).contains(&status)
}

pub fn is_bodyless_status(status: u16) -> bool {
    matches!(status, 204 | 205 | 304)
}

pub fn is_body_method(method: &str) -> bool {
    matches!(
        method.to_ascii_uppercase().as_str(),
        "POST" | "PUT" | "PATCH"
    )
}

/// Idempotent read methods a host may resend after a transient network failure; writes never qualify.
pub fn is_safe_read_method(method: &str) -> bool {
    matches!(
        method.to_ascii_uppercase().as_str(),
        "GET" | "HEAD" | "OPTIONS"
    )
}

/// Any method that is not a safe read (POST/PUT/PATCH/DELETE and non-read tokens) is treated as a write.
pub fn is_write_method(method: &str) -> bool {
    !is_safe_read_method(method)
}
