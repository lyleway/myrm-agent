//! Handshake HTTP request construction and reply verification.

use serde::Serialize;
use serde_json::Value;

use crate::crypto::{b64url_decode, b64url_encode, E2EESession, Handshake};
use crate::error::CoreError;
use crate::protocol::constants::{is_ok_status, E2EE_PROTOCOL_VERSION};
use crate::protocol::http::{header_value, HttpHeader, HttpRequestSpec, HttpResponse};

#[derive(Serialize)]
struct HelloPayload<'a> {
    #[serde(rename = "type")]
    kind: &'a str,
    version: u8,
    msg: &'a str,
}

pub(crate) fn build_hello_request(
    origin_text: &str,
    handshake_path: &str,
    cookie_header: Option<&str>,
    hello: &[u8],
) -> Result<HttpRequestSpec, CoreError> {
    let payload = HelloPayload {
        kind: "e2ee_hello",
        version: E2EE_PROTOCOL_VERSION,
        msg: &b64url_encode(hello),
    };
    let body = serde_json::to_vec(&payload).map_err(|err| CoreError::Internal {
        detail: err.to_string(),
    })?;
    let mut headers = vec![HttpHeader {
        name: "Content-Type".to_string(),
        value: "application/json".to_string(),
    }];
    if let Some(cookie) = cookie_header.filter(|value| !value.is_empty()) {
        headers.push(HttpHeader {
            name: "Cookie".to_string(),
            value: cookie.to_string(),
        });
    }
    Ok(HttpRequestSpec {
        method: "POST".to_string(),
        url: format!("{origin_text}{handshake_path}"),
        headers,
        body: Some(body),
        follow_redirects: false,
    })
}

/// Validate the desktop's answer and complete the handshake, returning the established session.
pub(crate) fn complete_handshake(
    handshake: &mut Handshake,
    desktop_key: &[u8; 32],
    response: &HttpResponse,
) -> Result<E2EESession, CoreError> {
    if response.status == 426 {
        return Err(CoreError::UpgradeRequired);
    }
    if !is_ok_status(response.status) {
        return Err(CoreError::HandshakeRejected {
            status: response.status,
            detail: rejection_detail(&response.body),
            retry_after_seconds: header_value(&response.headers, "retry-after")
                .and_then(|value| value.trim().parse().ok()),
        });
    }
    let body =
        std::str::from_utf8(&response.body).map_err(|_| CoreError::InvalidHandshakeReply {
            detail: "handshake reply is not UTF-8".to_string(),
        })?;
    let parsed: Value =
        serde_json::from_str(body).map_err(|_| CoreError::InvalidHandshakeReply {
            detail: "handshake reply is not JSON".to_string(),
        })?;
    let data = parsed
        .get("data")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::InvalidHandshakeReply {
            detail: "Unexpected handshake reply".to_string(),
        })?;
    if data.get("type").and_then(Value::as_str) != Some("e2ee_ready") {
        return Err(CoreError::InvalidHandshakeReply {
            detail: "Unexpected handshake reply".to_string(),
        });
    }
    let version_ok = data
        .get("version")
        .map(|value| value.as_u64() == Some(u64::from(E2EE_PROTOCOL_VERSION)))
        .unwrap_or(false);
    if !version_ok {
        return Err(CoreError::InvalidHandshakeReply {
            detail: "Unexpected handshake reply".to_string(),
        });
    }
    let msg = data
        .get("msg")
        .and_then(Value::as_str)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| CoreError::InvalidHandshakeReply {
            detail: "Unexpected handshake reply".to_string(),
        })?;
    let reply = b64url_decode(msg).map_err(|_| CoreError::InvalidHandshakeReply {
        detail: "handshake reply message is not base64".to_string(),
    })?;
    let payload = handshake.read_message(&reply)?;
    let session_id = String::from_utf8(payload).map_err(|_| CoreError::InvalidHandshakeReply {
        detail: "handshake reply carries no session".to_string(),
    })?;
    if session_id.is_empty() || session_id.len() > 512 {
        return Err(CoreError::InvalidHandshakeReply {
            detail: "handshake reply carries no session".to_string(),
        });
    }
    let keys = handshake.split()?;
    E2EESession::new(session_id, Some(*desktop_key), keys)
}

fn rejection_detail(body: &[u8]) -> String {
    if let Ok(value) = serde_json::from_slice::<Value>(body) {
        let candidate = value.get("detail").and_then(|detail| {
            detail
                .as_str()
                .or_else(|| detail.get("message").and_then(Value::as_str))
        });
        if let Some(text) = candidate {
            return truncate(text, 160);
        }
    }
    "handshake refused".to_string()
}

fn truncate(text: &str, limit: usize) -> String {
    if text.chars().count() <= limit {
        return text.to_string();
    }
    text.chars().take(limit).collect()
}
