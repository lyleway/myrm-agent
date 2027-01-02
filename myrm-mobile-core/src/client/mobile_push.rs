//! Native push device registration requests and plaintext-free outer payload parsing.
//!
//! Device registration is filed over the sealed mobile channel with the hub-list pair token (the server rejects
//! chat-scoped control tokens on these device-wide routes). The outer push payload is a closed three-field contract
//! (`type`, `chatId`, `envelope`); any additional outer key is rejected so notification text can never leak outside
//! the sealed envelope.

use std::sync::Arc;

use serde_json::{Map, Value};

use crate::client::objects::{MobileClient, PreparedRequest};
use crate::error::CoreError;
use crate::protocol::constants::{MOBILE_PUSH_REGISTER_PATH, MOBILE_PUSH_UNREGISTER_PATH};
use crate::protocol::http::HttpHeader;

const MAX_DEVICE_ID_LEN: usize = 128;
const MAX_HOST_ID_LEN: usize = 64;
const MAX_PUSH_TOKEN_CHARS: usize = 4096;
const MAX_CHAT_ID_LEN: usize = 128;
const MAX_ENVELOPE_CHARS: usize = 16384;

/// Closed outer push types from the desktop's `MobilePushType` vocabulary.
#[derive(Debug, Clone, Copy, PartialEq, Eq, uniffi::Enum)]
pub enum MobilePushType {
    ApprovalRequest,
    TurnComplete,
    TurnFailed,
    Message,
    BackgroundTask,
    System,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct MobilePushPayloadDto {
    /// Outer closed-set type; detailed content only lives inside the sealed envelope.
    pub push_type: MobilePushType,
    pub chat_id: Option<String>,
    pub envelope: String,
}

/// Strictly parse the transport-visible APNs/FCM outer payload: exactly `type`, `chatId` and `envelope`.
#[uniffi::export]
pub fn parse_mobile_push_payload(json: String) -> Result<MobilePushPayloadDto, CoreError> {
    let value: Value = serde_json::from_str(&json).map_err(|err| CoreError::InvalidJson {
        detail: format!("mobile push payload: {err}"),
    })?;
    let object = value
        .as_object()
        .ok_or_else(|| invalid_response("mobile push payload must be an object"))?;
    if let Some(extra) = object
        .keys()
        .find(|key| !matches!(key.as_str(), "type" | "chatId" | "envelope"))
    {
        return Err(invalid_response(format!(
            "unexpected outer push payload field {extra}"
        )));
    }
    let type_text = object
        .get("type")
        .and_then(Value::as_str)
        .ok_or_else(|| invalid_response("missing string field type"))?;
    let push_type = parse_push_type(type_text)
        .ok_or_else(|| invalid_response("unsupported mobile push type"))?;
    let chat_id = match object.get("chatId") {
        Some(Value::Null) => None,
        Some(Value::String(value)) => {
            if !is_valid_chat_id(value) {
                return Err(invalid_response("invalid chatId field"));
            }
            Some(value.clone())
        }
        Some(_) => return Err(invalid_response("field chatId must be a string or null")),
        None => return Err(invalid_response("missing chatId field")),
    };
    let envelope = object
        .get("envelope")
        .and_then(Value::as_str)
        .ok_or_else(|| invalid_response("missing string field envelope"))?;
    if !is_valid_envelope(envelope) {
        return Err(invalid_response(
            "envelope must be a non-empty base64 ciphertext",
        ));
    }
    Ok(MobilePushPayloadDto {
        push_type,
        chat_id,
        envelope: envelope.to_string(),
    })
}

#[uniffi::export]
impl MobileClient {
    /// Sealed POST registering this device's APNs/FCM token (`POST /remote-access/mobile/push/register`).
    /// Activate the hub-list token in the core slot before sending; the server rejects control tokens.
    pub fn prepare_push_register_request(
        &self,
        device_id: String,
        transport: String,
        token: String,
        host_id: Option<String>,
    ) -> Result<Arc<PreparedRequest>, CoreError> {
        let body = push_register_body(device_id, transport, token, host_id)?;
        self.prepare_request(
            "POST".to_string(),
            MOBILE_PUSH_REGISTER_PATH.to_string(),
            Some(body.into_bytes()),
            vec![HttpHeader {
                name: "Content-Type".to_string(),
                value: "application/json".to_string(),
            }],
        )
    }

    /// Sealed POST removing this device's push registration (`POST /remote-access/mobile/push/unregister`).
    pub fn prepare_push_unregister_request(
        &self,
        device_id: String,
        transport: Option<String>,
        host_id: Option<String>,
    ) -> Result<Arc<PreparedRequest>, CoreError> {
        let body = push_unregister_body(device_id, transport, host_id)?;
        self.prepare_request(
            "POST".to_string(),
            MOBILE_PUSH_UNREGISTER_PATH.to_string(),
            Some(body.into_bytes()),
            vec![HttpHeader {
                name: "Content-Type".to_string(),
                value: "application/json".to_string(),
            }],
        )
    }
}

fn parse_push_type(value: &str) -> Option<MobilePushType> {
    match value {
        "approval_request" => Some(MobilePushType::ApprovalRequest),
        "turn_complete" => Some(MobilePushType::TurnComplete),
        "turn_failed" => Some(MobilePushType::TurnFailed),
        "message" => Some(MobilePushType::Message),
        "background_task" => Some(MobilePushType::BackgroundTask),
        "system" => Some(MobilePushType::System),
        _ => None,
    }
}

fn push_register_body(
    device_id: String,
    transport: String,
    token: String,
    host_id: Option<String>,
) -> Result<String, CoreError> {
    let device_id = validate_device_id(&device_id)?;
    let transport = validate_transport(&transport)?;
    let token = validate_push_token(&token)?;
    let host_id = validate_optional_host_id(host_id)?;
    let mut body = Map::new();
    body.insert("deviceId".to_string(), Value::String(device_id));
    body.insert("transport".to_string(), Value::String(transport));
    body.insert("token".to_string(), Value::String(token));
    if let Some(host_id) = host_id {
        body.insert("hostId".to_string(), Value::String(host_id));
    }
    serde_json::to_string(&Value::Object(body)).map_err(|err| CoreError::Internal {
        detail: err.to_string(),
    })
}

fn push_unregister_body(
    device_id: String,
    transport: Option<String>,
    host_id: Option<String>,
) -> Result<String, CoreError> {
    let device_id = validate_device_id(&device_id)?;
    let transport = match transport {
        Some(value) => Some(validate_transport(&value)?),
        None => None,
    };
    let host_id = validate_optional_host_id(host_id)?;
    let mut body = Map::new();
    body.insert("deviceId".to_string(), Value::String(device_id));
    if let Some(transport) = transport {
        body.insert("transport".to_string(), Value::String(transport));
    }
    if let Some(host_id) = host_id {
        body.insert("hostId".to_string(), Value::String(host_id));
    }
    serde_json::to_string(&Value::Object(body)).map_err(|err| CoreError::Internal {
        detail: err.to_string(),
    })
}

fn validate_device_id(raw: &str) -> Result<String, CoreError> {
    let valid = !raw.is_empty()
        && raw.len() <= MAX_DEVICE_ID_LEN
        && raw
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b':' | b'-'));
    if !valid {
        return Err(CoreError::InvalidRequest {
            detail: "push device id is invalid".to_string(),
        });
    }
    Ok(raw.to_string())
}

fn validate_transport(raw: &str) -> Result<String, CoreError> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "apns" => Ok("apns".to_string()),
        "fcm" => Ok("fcm".to_string()),
        _ => Err(CoreError::InvalidRequest {
            detail: "push transport must be apns or fcm".to_string(),
        }),
    }
}

fn validate_push_token(raw: &str) -> Result<String, CoreError> {
    let valid = !raw.is_empty()
        && raw.chars().count() <= MAX_PUSH_TOKEN_CHARS
        && !raw.chars().any(|ch| ch.is_whitespace() || ch.is_control());
    if !valid {
        return Err(CoreError::InvalidRequest {
            detail: "push token must be a single printable value".to_string(),
        });
    }
    Ok(raw.to_string())
}

fn validate_optional_host_id(raw: Option<String>) -> Result<Option<String>, CoreError> {
    let Some(value) = raw else {
        return Ok(None);
    };
    let valid = !value.is_empty()
        && value.len() <= MAX_HOST_ID_LEN
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'));
    if !valid {
        return Err(CoreError::InvalidRequest {
            detail: "push host id is invalid".to_string(),
        });
    }
    Ok(Some(value))
}

fn is_valid_chat_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= MAX_CHAT_ID_LEN
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b':' | b'-'))
}

fn is_valid_envelope(value: &str) -> bool {
    !value.is_empty()
        && value.chars().count() <= MAX_ENVELOPE_CHARS
        && value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'+' | b'/' | b'=' | b'-')
        })
}

fn invalid_response(detail: impl Into<String>) -> CoreError {
    CoreError::InvalidResponse {
        detail: detail.into(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn register_and_unregister_bodies_match_the_desktop_schema() {
        let register = push_register_body(
            "device-a".into(),
            " APNS ".into(),
            "a1b2c3d4".into(),
            Some("host_1".into()),
        )
        .unwrap();
        let value: Value = serde_json::from_str(&register).unwrap();
        assert_eq!(
            value,
            serde_json::json!({
                "deviceId": "device-a",
                "transport": "apns",
                "token": "a1b2c3d4",
                "hostId": "host_1"
            })
        );
        let no_host =
            push_register_body("device-b".into(), "FCM".into(), "fcm-1".into(), None).unwrap();
        let value: Value = serde_json::from_str(&no_host).unwrap();
        assert_eq!(value["transport"], "fcm");
        assert!(value.get("hostId").is_none());

        let unregister = push_unregister_body(
            "device-a".into(),
            Some(" FCM ".into()),
            Some("host_1".into()),
        )
        .unwrap();
        let value: Value = serde_json::from_str(&unregister).unwrap();
        assert_eq!(
            value,
            serde_json::json!({
                "deviceId": "device-a",
                "transport": "fcm",
                "hostId": "host_1"
            })
        );
        let bare = push_unregister_body("device-a".into(), None, None).unwrap();
        let value: Value = serde_json::from_str(&bare).unwrap();
        assert_eq!(value, serde_json::json!({"deviceId": "device-a"}));
    }

    #[test]
    fn push_registration_inputs_are_validated_without_leaking_tokens() {
        assert!(validate_device_id("device-1:a.b_c").is_ok());
        for bad in ["", "bad device", "bad/device", &"d".repeat(129)] {
            assert!(validate_device_id(bad).is_err(), "device id {bad:?}");
        }
        assert!(validate_transport("apns").is_ok());
        assert!(validate_transport(" FCM ").is_ok());
        assert!(validate_transport("web_push").is_err());
        assert!(validate_push_token("a1b2c3d4").is_ok());
        for bad in ["", "bad token", "line\nbreak", "\u{7f}"] {
            assert!(validate_push_token(bad).is_err(), "token {bad:?}");
        }
        assert!(validate_push_token(&"x".repeat(4097)).is_err());
        assert!(validate_optional_host_id(Some("host_1".into())).is_ok());
        for bad in ["", "bad host", "bad/host", &"h".repeat(65)] {
            assert!(validate_optional_host_id(Some(bad.into())).is_err());
        }
    }
}
