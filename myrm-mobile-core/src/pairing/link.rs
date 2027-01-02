//! Pairing link parsing: secret fragment, relay landing path and channel inference.

use serde_json::Value;
use url::Url;

use crate::crypto::{b64url_decode, b64url_encode};
use crate::error::CoreError;
use crate::pairing::profile::{classify_channel, is_valid_relay_device_id, MobileChannel};
use crate::protocol::request::origin_string;

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct PairTokenClaimsDto {
    pub chat_id: Option<String>,
    pub purpose: Option<String>,
    pub exp: Option<i64>,
    pub iat: Option<i64>,
    pub jti: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct PairingLinkInfo {
    /// The exact link as scanned. It contains the pair token; never log or persist it as-is.
    pub original_url: String,
    /// Navigation URL with the pair parameter removed from the fragment and no relay device prefix.
    pub sanitized_url: String,
    pub origin: String,
    pub channel: MobileChannel,
    pub relay_device_id: Option<String>,
    pub landing_request_url: Option<String>,
    /// Origin + post-landing path + query, without a fragment.
    pub target_url: String,
    pub target_path: String,
    pub query: Option<String>,
    pub desktop_public_key_b64: Option<String>,
    pub pair_token: Option<String>,
    pub pair_token_claims: Option<PairTokenClaimsDto>,
}

/// Parse `#e2ee=<desktop key>&pair=<token>` without ever putting the fragment on the wire.
#[uniffi::export]
pub fn parse_pairing_link(link: String) -> Result<PairingLinkInfo, CoreError> {
    parse_pairing_link_str(&link)
}

pub(crate) fn parse_pairing_link_str(link: &str) -> Result<PairingLinkInfo, CoreError> {
    if link.chars().any(char::is_control) {
        return Err(CoreError::InvalidPairingLink {
            detail: "link contains a control character".to_string(),
        });
    }
    let before_fragment = link.split_once('#').map(|(head, _)| head).unwrap_or(link);
    if before_fragment.contains('\\') {
        return Err(CoreError::InvalidPairingLink {
            detail: "link path contains a backslash".to_string(),
        });
    }
    let parsed = Url::parse(link).map_err(|_| CoreError::InvalidPairingLink {
        detail: "link is not an absolute URL".to_string(),
    })?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return Err(CoreError::InvalidPairingLink {
            detail: "link must use http or https".to_string(),
        });
    }
    if parsed.host_str().is_none() {
        return Err(CoreError::InvalidPairingLink {
            detail: "link needs a host".to_string(),
        });
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err(CoreError::InvalidPairingLink {
            detail: "link must not carry credentials".to_string(),
        });
    }
    let origin = origin_string(&parsed);
    let raw_fragment = link
        .split_once('#')
        .map(|(_, fragment)| fragment)
        .unwrap_or("");
    let parameters = parse_fragment(raw_fragment)?;
    let desktop_public_key_b64 = first_param(&parameters, "e2ee").filter(|value| !value.is_empty());
    if let Some(key) = desktop_public_key_b64 {
        let decoded = b64url_decode(key).map_err(|_| CoreError::InvalidPairingLink {
            detail: "desktop public key is not valid base64".to_string(),
        })?;
        if decoded.len() != 32 {
            return Err(CoreError::InvalidPairingLink {
                detail: "desktop public key must be 32 bytes".to_string(),
            });
        }
    }
    let pair_token = first_param(&parameters, "pair").filter(|value| !value.is_empty());
    let pair_token_claims = pair_token.and_then(parse_pair_token_claims_str);
    let sanitized_fragment = sanitize_fragment(raw_fragment);
    let query = parsed.query().map(str::to_string);
    let query_suffix = query
        .as_ref()
        .map(|value| format!("?{value}"))
        .unwrap_or_default();

    let raw_path = parsed.path().to_string();
    let (channel, relay_device_id, landing_request_url, target_path) =
        if let Some(after_d) = raw_path.strip_prefix("/d/") {
            let (device, rest) = match after_d.split_once('/') {
                Some((device, rest)) => (device, Some(rest)),
                None => (after_d, None),
            };
            if !is_valid_relay_device_id(device) {
                return Err(CoreError::InvalidPairingLink {
                    detail: "relay device id is malformed".to_string(),
                });
            }
            if parsed.scheme() != "https" {
                return Err(CoreError::InvalidPairingLink {
                    detail: "supported relay links must use HTTPS".to_string(),
                });
            }
            let target_path = match rest {
                None => "/mobile".to_string(),
                Some(rest) => format!("/{}", rest.trim_start_matches('/')),
            };
            let landing_request_url = format!("{origin}{raw_path}{query_suffix}");
            (
                MobileChannel::SelfHostedRelay,
                Some(device.to_string()),
                Some(landing_request_url),
                target_path,
            )
        } else {
            let channel = classify_channel(&parsed);
            if channel == MobileChannel::PublicTunnel && parsed.scheme() != "https" {
                return Err(CoreError::InvalidPairingLink {
                    detail: "public tunnel links must use HTTPS".to_string(),
                });
            }
            (channel, None, None, raw_path)
        };

    let target_url = format!("{origin}{target_path}{query_suffix}");
    let fragment_suffix = if sanitized_fragment.is_empty() {
        String::new()
    } else {
        format!("#{sanitized_fragment}")
    };
    let sanitized_url = format!("{target_url}{fragment_suffix}");
    Ok(PairingLinkInfo {
        original_url: link.to_string(),
        sanitized_url,
        origin,
        channel,
        relay_device_id,
        landing_request_url,
        target_url,
        target_path,
        query,
        desktop_public_key_b64: desktop_public_key_b64.map(str::to_string),
        pair_token: pair_token.map(str::to_string),
        pair_token_claims,
    })
}

fn parse_fragment(fragment: &str) -> Result<Vec<(String, String)>, CoreError> {
    let mut parameters = Vec::new();
    for segment in fragment.split('&').filter(|segment| !segment.is_empty()) {
        let (raw_key, raw_value) = segment.split_once('=').unwrap_or((segment, ""));
        parameters.push((
            decode_form_component(raw_key)?,
            decode_form_component(raw_value)?,
        ));
    }
    Ok(parameters)
}

fn first_param<'a>(parameters: &'a [(String, String)], name: &str) -> Option<&'a str> {
    parameters
        .iter()
        .find(|(key, _)| key == name)
        .map(|(_, value)| value.as_str())
}

fn sanitize_fragment(fragment: &str) -> String {
    let mut kept = Vec::new();
    for segment in fragment.split('&').filter(|segment| !segment.is_empty()) {
        let (raw_key, _) = segment.split_once('=').unwrap_or((segment, ""));
        let key = decode_form_component(raw_key).unwrap_or_default();
        if key != "pair" {
            kept.push(segment);
        }
    }
    kept.join("&")
}

fn decode_form_component(value: &str) -> Result<String, CoreError> {
    let replaced = value.replace('+', " ");
    percent_decode_string(&replaced)
}

fn percent_decode_string(value: &str) -> Result<String, CoreError> {
    let bytes = value.as_bytes();
    let mut decoded = Vec::with_capacity(bytes.len());
    let mut index = 0usize;
    while index < bytes.len() {
        if bytes[index] == b'%' {
            if index + 2 >= bytes.len() {
                return Err(CoreError::InvalidPairingLink {
                    detail: "truncated percent escape".to_string(),
                });
            }
            let (Some(high), Some(low)) =
                (hex_digit(bytes[index + 1]), hex_digit(bytes[index + 2]))
            else {
                return Err(CoreError::InvalidPairingLink {
                    detail: "invalid percent escape".to_string(),
                });
            };
            decoded.push((high << 4) | low);
            index += 3;
        } else {
            decoded.push(bytes[index]);
            index += 1;
        }
    }
    String::from_utf8(decoded).map_err(|_| CoreError::InvalidPairingLink {
        detail: "fragment is not UTF-8".to_string(),
    })
}

fn hex_digit(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

/// Read the (unverified) claims of a pair token; the desktop verifies the HMAC signature on every use.
#[uniffi::export]
pub fn parse_pair_token_claims(token: String) -> Option<PairTokenClaimsDto> {
    parse_pair_token_claims_str(&token)
}

pub(crate) fn parse_pair_token_claims_str(token: &str) -> Option<PairTokenClaimsDto> {
    let (body_b64, _signature) = token.rsplit_once('.')?;
    let raw = b64url_decode(body_b64).ok()?;
    let value: Value = serde_json::from_slice(&raw).ok()?;
    let object = value.as_object()?;
    Some(PairTokenClaimsDto {
        chat_id: object
            .get("chat_id")
            .and_then(Value::as_str)
            .map(str::to_string),
        purpose: object
            .get("purpose")
            .and_then(Value::as_str)
            .map(str::to_string),
        exp: object.get("exp").and_then(Value::as_i64),
        iat: object.get("iat").and_then(Value::as_i64),
        jti: object
            .get("jti")
            .and_then(Value::as_str)
            .map(str::to_string),
    })
}

/// Encode a desktop public key exactly as pairing links spell it.
pub fn encode_desktop_public_key(public_key: &[u8]) -> Result<String, CoreError> {
    if public_key.len() != 32 {
        return Err(CoreError::InvalidKey {
            detail: "Invalid public key length".to_string(),
        });
    }
    Ok(b64url_encode(public_key))
}
