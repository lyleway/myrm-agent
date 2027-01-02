//! Absolute URL / decoded-path derivation and sealed request construction.

use url::Url;

use crate::crypto::{E2EESession, FrameContext, FrameKind};
use crate::error::CoreError;
use crate::protocol::constants::{
    is_body_method, E2EE_CONTENT_TYPE, E2EE_PAIR_HEADER, E2EE_SESSION_HEADER,
};
use crate::protocol::http::{validate_extra_headers, HttpHeader, HttpRequestSpec};

/// Validate and normalize a base URL to its origin (`scheme://host[:port]`, no trailing slash).
pub(crate) fn normalize_origin(base_url: &str) -> Result<(Url, String), CoreError> {
    let url = Url::parse(base_url).map_err(|_| CoreError::InvalidProfile {
        detail: "base_url must be an absolute http(s) URL".to_string(),
    })?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err(CoreError::InvalidProfile {
            detail: "base_url must use http or https".to_string(),
        });
    }
    if url.host_str().is_none() {
        return Err(CoreError::InvalidProfile {
            detail: "base_url needs a host".to_string(),
        });
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err(CoreError::InvalidProfile {
            detail: "base_url must not carry credentials".to_string(),
        });
    }
    if url.query().is_some() || url.fragment().is_some() {
        return Err(CoreError::InvalidProfile {
            detail: "base_url must be an origin without query or fragment".to_string(),
        });
    }
    if url.path() != "/" {
        return Err(CoreError::InvalidProfile {
            detail: "base_url must be an origin without a path".to_string(),
        });
    }
    let origin = origin_string(&url);
    Ok((url, origin))
}

pub(crate) fn origin_string(url: &Url) -> String {
    let scheme = url.scheme();
    let host = match url.host_str() {
        Some(host) if host.contains(':') => format!("[{host}]"),
        Some(host) => host.to_string(),
        None => String::new(),
    };
    match url.port() {
        Some(port) => format!("{scheme}://{host}:{port}"),
        None => format!("{scheme}://{host}"),
    }
}

pub(crate) fn normalize_method(method: &str) -> Result<String, CoreError> {
    if method.is_empty()
        || !method.bytes().all(|byte| {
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
        })
    {
        return Err(CoreError::InvalidRequest {
            detail: "HTTP method must be a non-empty token".to_string(),
        });
    }
    Ok(method.to_ascii_uppercase())
}

/// Decode `%XX` escapes into bytes and read them as UTF-8, refusing malformed sequences.
pub(crate) fn percent_decode_path(path: &str) -> Result<String, CoreError> {
    let bytes = path.as_bytes();
    let mut decoded = Vec::with_capacity(bytes.len());
    let mut index = 0usize;
    while index < bytes.len() {
        if bytes[index] == b'%' {
            if index + 2 >= bytes.len() {
                return Err(CoreError::InvalidRequest {
                    detail: "truncated percent escape in path".to_string(),
                });
            }
            let high = hex_value(bytes[index + 1]);
            let low = hex_value(bytes[index + 2]);
            let (Some(high), Some(low)) = (high, low) else {
                return Err(CoreError::InvalidRequest {
                    detail: "invalid percent escape in path".to_string(),
                });
            };
            decoded.push((high << 4) | low);
            index += 3;
        } else {
            decoded.push(bytes[index]);
            index += 1;
        }
    }
    let text = String::from_utf8(decoded).map_err(|_| CoreError::InvalidRequest {
        detail: "decoded path is not valid UTF-8".to_string(),
    })?;
    if text.chars().any(|ch| matches!(ch, '\0' | '\r' | '\n')) {
        return Err(CoreError::InvalidRequest {
            detail: "path contains a control character".to_string(),
        });
    }
    if !text.starts_with('/') {
        return Err(CoreError::InvalidRequest {
            detail: "path must start with /".to_string(),
        });
    }
    Ok(text)
}

fn hex_value(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

/// Build the wire URL from an origin and an absolute path/query target, plus the decoded frame path.
pub(crate) fn build_target(
    origin: &Url,
    origin_text: &str,
    target: &str,
) -> Result<(String, String), CoreError> {
    if !target.starts_with('/') || target.starts_with("//") || target.contains('\\') {
        return Err(CoreError::InvalidRequest {
            detail: "target must be a single-slash origin-relative path".to_string(),
        });
    }
    if target.contains('#') {
        return Err(CoreError::InvalidRequest {
            detail: "fragments are never sent in an API target".to_string(),
        });
    }
    if target.chars().any(|ch| ch.is_control()) {
        return Err(CoreError::InvalidRequest {
            detail: "target contains a control character".to_string(),
        });
    }
    let combined = format!("{origin_text}{target}");
    let parsed = Url::parse(&combined).map_err(|_| CoreError::InvalidRequest {
        detail: "target is not a valid URL".to_string(),
    })?;
    if parsed.scheme() != origin.scheme()
        || parsed.host_str() != origin.host_str()
        || parsed.port_or_known_default() != origin.port_or_known_default()
    {
        return Err(CoreError::InvalidRequest {
            detail: "request target changes the host".to_string(),
        });
    }
    if parsed.fragment().is_some() {
        return Err(CoreError::InvalidRequest {
            detail: "fragments are never sent in an API target".to_string(),
        });
    }
    let decoded_path = percent_decode_path(parsed.path())?;
    Ok((parsed.as_str().to_string(), decoded_path))
}

/// Everything needed to seal one logical request and later re-seal it after a session recovery.
pub struct SealedRequestPlan {
    pub request: HttpRequestSpec,
    pub context: FrameContext,
    pub method: String,
    pub target: String,
    pub plaintext_body: Option<Vec<u8>>,
    pub extra_headers: Vec<HttpHeader>,
}

pub struct TargetOrigin<'a> {
    pub url: &'a Url,
    pub text: &'a str,
}

pub struct SealedRequestInput<'a> {
    pub session: &'a E2EESession,
    pub pair_token: Option<&'a str>,
    pub method: &'a str,
    pub target: &'a str,
    pub body: Option<Vec<u8>>,
    pub extra_headers: &'a [HttpHeader],
    pub cookie_header: Option<&'a str>,
}

pub fn build_sealed_request(
    origin: TargetOrigin<'_>,
    input: SealedRequestInput<'_>,
) -> Result<SealedRequestPlan, CoreError> {
    let method = normalize_method(input.method)?;
    if input.body.is_some() && !is_body_method(&method) {
        return Err(CoreError::InvalidRequest {
            detail: "Only a text body on POST, PUT and PATCH can be sealed".to_string(),
        });
    }
    let validated_headers = validate_extra_headers(input.extra_headers)?;
    let (url, decoded_path) = build_target(origin.url, origin.text, input.target)?;
    let context = FrameContext {
        method: method.clone(),
        path: decoded_path,
    };

    let mut headers: Vec<HttpHeader> = Vec::with_capacity(validated_headers.len() + 4);
    let sealed_body = match &input.body {
        Some(bytes) if !bytes.is_empty() => {
            let envelope = input
                .session
                .seal_envelope(FrameKind::Body, &context, bytes)?;
            Some(envelope.into_bytes())
        }
        Some(bytes) => Some(bytes.clone()),
        None => None,
    };
    let body_is_sealed = matches!(&sealed_body, Some(bytes) if !bytes.is_empty());
    for header in validated_headers {
        if body_is_sealed && header.name.eq_ignore_ascii_case("content-type") {
            continue;
        }
        headers.push(header);
    }
    if let Some(cookie) = input.cookie_header.filter(|value| !value.is_empty()) {
        headers.push(HttpHeader {
            name: "Cookie".to_string(),
            value: cookie.to_string(),
        });
    }
    headers.push(HttpHeader {
        name: E2EE_SESSION_HEADER.to_string(),
        value: input.session.session_id().to_string(),
    });
    if let Some(token) = input.pair_token.filter(|value| !value.is_empty()) {
        let sealed = input
            .session
            .seal(FrameKind::Pair, &context, token.as_bytes())?;
        headers.push(HttpHeader {
            name: E2EE_PAIR_HEADER.to_string(),
            value: sealed,
        });
    }
    if body_is_sealed {
        headers.push(HttpHeader {
            name: "Content-Type".to_string(),
            value: E2EE_CONTENT_TYPE.to_string(),
        });
    }
    Ok(SealedRequestPlan {
        request: HttpRequestSpec {
            method: method.clone(),
            url,
            headers,
            body: sealed_body,
            follow_redirects: false,
        },
        context,
        method,
        target: input.target.to_string(),
        plaintext_body: input.body,
        extra_headers: input.extra_headers.to_vec(),
    })
}
