//! Unpadded URL-safe base64 used by the E2EE wire format.

use base64::engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD};
use base64::Engine;

use crate::error::CoreError;

/// Encode bytes as unpadded URL-safe base64, the spelling every E2EE header and frame uses.
pub fn b64url_encode(data: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(data)
}

/// Decode unpadded or padded URL-safe base64; the standard alphabet is accepted too because browsers do.
pub fn b64url_decode(value: &str) -> Result<Vec<u8>, CoreError> {
    if !value.is_ascii() {
        return Err(CoreError::InvalidBase64 {
            detail: "non-ASCII input".to_string(),
        });
    }
    if let Ok(bytes) = URL_SAFE_NO_PAD.decode(value) {
        return Ok(bytes);
    }
    let trimmed = value.trim_end_matches('=');
    let padding = value.len() - trimmed.len();
    if trimmed.len() % 4 == 1 || padding > 2 || (padding > 0 && !value.len().is_multiple_of(4)) {
        return Err(CoreError::InvalidBase64 {
            detail: "malformed input".to_string(),
        });
    }
    let normalized = trimmed.replace('-', "+").replace('_', "/");
    let padded = format!("{normalized}{}", "=".repeat((4 - normalized.len() % 4) % 4));
    STANDARD
        .decode(padded)
        .map_err(|_| CoreError::InvalidBase64 {
            detail: "malformed input".to_string(),
        })
}
