//! Voice WebSocket ticket response parsing (`POST /api/v1/remote-access/pairing-token/ws-ticket`).

use serde_json::Value;

use crate::error::CoreError;

/// Extract the short-lived `mobile_ws` ticket from the desktop's sealed JSON response.
///
/// The request that produces this response is built by
/// [`crate::MobileClient::prepare_voice_ticket_request`]; the returned ticket is placed in the WebSocket query
/// string (`?ticket=...`) and is intentionally never persisted by the core.
#[uniffi::export]
pub fn parse_voice_ticket_response(json: String) -> Result<String, CoreError> {
    let value: Value = serde_json::from_str(&json).map_err(|err| CoreError::InvalidJson {
        detail: format!("voice ticket response: {err}"),
    })?;
    let root = value
        .as_object()
        .ok_or_else(|| invalid_response("voice ticket response must be an object"))?;
    if let Some(success) = root.get("success") {
        if success.as_bool() != Some(true) {
            return Err(invalid_response("voice ticket response was not successful"));
        }
    }
    let data = root
        .get("data")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("voice ticket response has no data object"))?;
    let ticket = data
        .get("ticket")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|ticket| !ticket.is_empty())
        .ok_or_else(|| invalid_response("voice ticket response has no ticket"))?;
    Ok(ticket.to_string())
}

fn invalid_response(detail: impl Into<String>) -> CoreError {
    CoreError::InvalidResponse {
        detail: detail.into(),
    }
}
