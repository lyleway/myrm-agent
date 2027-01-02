//! HTTP request/response records shared with native transports and header rules.

use serde_json::Value;

use crate::error::CoreError;

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct HttpHeader {
    pub name: String,
    pub value: String,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct HttpRequestSpec {
    pub method: String,
    pub url: String,
    pub headers: Vec<HttpHeader>,
    pub body: Option<Vec<u8>>,
    /// Always false for core-built requests: redirects must be surfaced, never followed automatically.
    pub follow_redirects: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct HttpResponse {
    pub status: u16,
    pub headers: Vec<HttpHeader>,
    pub body: Vec<u8>,
}

const FORBIDDEN_REQUEST_HEADERS: &[&str] = &[
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "keep-alive",
    "upgrade",
    "te",
    "trailer",
    "proxy-authorization",
    "proxy-authenticate",
    "cookie",
    "x-e2ee-session",
    "x-e2ee-pair-token",
];

pub(crate) fn header_value<'a>(headers: &'a [HttpHeader], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|header| header.name.eq_ignore_ascii_case(name))
        .map(|header| header.value.as_str())
}

pub(crate) fn media_type(headers: &[HttpHeader]) -> Option<String> {
    let raw = header_value(headers, "content-type")?;
    let media = raw.split(';').next()?.trim().to_ascii_lowercase();
    if media.is_empty() {
        None
    } else {
        Some(media)
    }
}

pub(crate) fn is_session_unknown_body(body: &[u8]) -> bool {
    let Ok(value) = serde_json::from_slice::<Value>(body) else {
        return false;
    };
    value.get("code").and_then(Value::as_str)
        == Some(crate::protocol::constants::E2EE_SESSION_UNKNOWN_CODE)
}

pub(crate) fn is_upgrade_body(body: &[u8]) -> bool {
    let Ok(value) = serde_json::from_slice::<Value>(body) else {
        return false;
    };
    value.pointer("/detail/code").and_then(Value::as_str)
        == Some(crate::protocol::constants::E2EE_UPGRADE_DETAIL_CODE)
}

pub(crate) fn validate_extra_headers(extra: &[HttpHeader]) -> Result<Vec<HttpHeader>, CoreError> {
    let mut validated = Vec::with_capacity(extra.len());
    for header in extra {
        let name = header.name.as_str();
        if name.is_empty() || !name.bytes().all(is_tchar) {
            return Err(CoreError::InvalidHeader {
                detail: format!("invalid header name length {}", name.len()),
            });
        }
        if header
            .value
            .bytes()
            .any(|byte| byte < 0x20 && byte != b'\t' || byte == 0x7f)
        {
            return Err(CoreError::InvalidHeader {
                detail: format!("header {name} carries a control character"),
            });
        }
        if FORBIDDEN_REQUEST_HEADERS
            .iter()
            .any(|reserved| name.eq_ignore_ascii_case(reserved))
            || name.to_ascii_lowercase().starts_with("proxy-")
        {
            return Err(CoreError::InvalidHeader {
                detail: format!("header {name} is managed by the core"),
            });
        }
        validated.push(header.clone());
    }
    Ok(validated)
}

fn is_tchar(byte: u8) -> bool {
    byte.is_ascii_alphanumeric()
        || matches!(
            byte,
            b'!' | b'#'
                | b'$'
                | b'%'
                | b'&'
                | b'\''
                | b'*'
                | b'+'
                | b'-'
                | b'.'
                | b'^'
                | b'_'
                | b'`'
                | b'|'
                | b'~'
        )
}
