//! Sealed attachment upload request helper with size limit validation.
//!
//! Shapes a single-file `multipart/form-data` form for `/api/v1/files/upload` and seals it through the regular
//! `MobileClient` request path. The server's 50 MiB per-file limit is enforced before any framing or network work.

use std::sync::Arc;

use crate::client::core::ClientCore;
use crate::client::objects::PreparedRequest;
use crate::crypto::{b64url_encode, generate_secret};
use crate::error::CoreError;
use crate::protocol::constants::ATTACHMENT_UPLOAD_PATH;
use crate::protocol::http::HttpHeader;

/// Per-file limit matching the desktop `/api/v1/files/upload` endpoint.
pub const MAX_ATTACHMENT_BYTES: u64 = 50 * 1024 * 1024;
const MAX_CHAT_ID_LEN: usize = 255;
const MAX_FILENAME_LEN: usize = 255;

#[uniffi::export]
pub fn attachment_max_bytes() -> u64 {
    MAX_ATTACHMENT_BYTES
}

pub(crate) fn prepare_attachment_upload_request(
    core: &Arc<ClientCore>,
    filename: String,
    content_type: String,
    content: Vec<u8>,
    chat_id: Option<String>,
) -> Result<Arc<PreparedRequest>, CoreError> {
    validate_attachment_size(content.len() as u64)?;
    let filename = validate_filename(&filename)?;
    let content_type = normalize_content_type(&content_type)?;
    let chat_id = normalize_chat_id(chat_id)?;
    let boundary = generate_boundary(&content, &filename, &content_type, chat_id.as_deref())?;
    let body = build_multipart_body(
        &boundary,
        &filename,
        &content_type,
        &content,
        chat_id.as_deref(),
    );
    let headers = vec![
        HttpHeader {
            name: "Accept".to_string(),
            value: "application/json".to_string(),
        },
        HttpHeader {
            name: "Content-Type".to_string(),
            value: format!("multipart/form-data; boundary={boundary}"),
        },
    ];
    core.prepare_request(
        "POST".to_string(),
        ATTACHMENT_UPLOAD_PATH.to_string(),
        Some(body),
        headers,
    )
}

fn validate_attachment_size(size: u64) -> Result<(), CoreError> {
    if size > MAX_ATTACHMENT_BYTES {
        return Err(CoreError::InvalidRequest {
            detail: format!(
                "attachment exceeds the {} MiB limit",
                MAX_ATTACHMENT_BYTES / (1024 * 1024)
            ),
        });
    }
    Ok(())
}

fn validate_filename(raw: &str) -> Result<String, CoreError> {
    if raw.trim().is_empty() {
        return Err(CoreError::InvalidRequest {
            detail: "attachment filename must not be empty".to_string(),
        });
    }
    if raw.chars().any(|ch| ch.is_control()) {
        return Err(CoreError::InvalidRequest {
            detail: "attachment filename contains a control character".to_string(),
        });
    }
    if raw.len() > MAX_FILENAME_LEN {
        return Err(CoreError::InvalidRequest {
            detail: "attachment filename is too long".to_string(),
        });
    }
    let mut escaped = String::with_capacity(raw.len());
    for ch in raw.chars() {
        match ch {
            '"' | '\\' => {
                escaped.push('\\');
                escaped.push(ch);
            }
            _ => escaped.push(ch),
        }
    }
    Ok(escaped)
}

fn normalize_content_type(raw: &str) -> Result<String, CoreError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Ok("application/octet-stream".to_string());
    }
    if trimmed.chars().any(|ch| ch.is_control()) || !trimmed.contains('/') {
        return Err(CoreError::InvalidRequest {
            detail: "attachment content type is invalid".to_string(),
        });
    }
    Ok(trimmed.to_string())
}

fn normalize_chat_id(raw: Option<String>) -> Result<Option<String>, CoreError> {
    let Some(value) = raw else {
        return Ok(None);
    };
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Ok(None);
    }
    if trimmed.len() > MAX_CHAT_ID_LEN || trimmed.chars().any(|ch| ch.is_control()) {
        return Err(CoreError::InvalidRequest {
            detail: "attachment chat id is invalid".to_string(),
        });
    }
    Ok(Some(trimmed.to_string()))
}

fn generate_boundary(
    content: &[u8],
    filename: &str,
    content_type: &str,
    chat_id: Option<&str>,
) -> Result<String, CoreError> {
    for _ in 0..4 {
        let secret = generate_secret()?;
        let boundary = format!("----myrm-mobile-{}", b64url_encode(&secret[..12]));
        let collides = content
            .windows(boundary.len())
            .any(|window| window == boundary.as_bytes())
            || filename.contains(&boundary)
            || content_type.contains(&boundary)
            || chat_id.is_some_and(|id| id.contains(&boundary));
        if !collides {
            return Ok(boundary);
        }
    }
    Err(CoreError::Internal {
        detail: "could not generate a unique multipart boundary".to_string(),
    })
}

fn build_multipart_body(
    boundary: &str,
    filename: &str,
    content_type: &str,
    content: &[u8],
    chat_id: Option<&str>,
) -> Vec<u8> {
    let mut body = Vec::with_capacity(content.len() + 256);
    body.extend_from_slice(format!("--{boundary}\r\n").as_bytes());
    body.extend_from_slice(
        format!("Content-Disposition: form-data; name=\"files\"; filename=\"{filename}\"\r\n")
            .as_bytes(),
    );
    body.extend_from_slice(format!("Content-Type: {content_type}\r\n\r\n").as_bytes());
    body.extend_from_slice(content);
    body.extend_from_slice(b"\r\n");
    if let Some(chat_id) = chat_id {
        body.extend_from_slice(format!("--{boundary}\r\n").as_bytes());
        body.extend_from_slice(b"Content-Disposition: form-data; name=\"chat_id\"\r\n\r\n");
        body.extend_from_slice(chat_id.as_bytes());
        body.extend_from_slice(b"\r\n");
    }
    body.extend_from_slice(format!("--{boundary}--\r\n").as_bytes());
    body
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn size_limit_matches_desktop_cap() {
        assert_eq!(MAX_ATTACHMENT_BYTES, 50 * 1024 * 1024);
        assert!(validate_attachment_size(0).is_ok());
        assert!(validate_attachment_size(MAX_ATTACHMENT_BYTES).is_ok());
        assert!(validate_attachment_size(MAX_ATTACHMENT_BYTES + 1).is_err());
    }

    #[test]
    fn multipart_body_carries_single_file_and_optional_chat_id() {
        let body = build_multipart_body(
            "boundary-1",
            "report.md",
            "text/markdown",
            b"# hello",
            Some("chat-1"),
        );
        let text = String::from_utf8(body).unwrap();
        assert!(text.starts_with("--boundary-1\r\n"));
        assert!(text.contains(
            "Content-Disposition: form-data; name=\"files\"; filename=\"report.md\"\r\n"
        ));
        assert!(text.contains("Content-Type: text/markdown\r\n\r\n# hello\r\n"));
        assert!(text.contains("Content-Disposition: form-data; name=\"chat_id\"\r\n\r\nchat-1\r\n"));
        assert!(text.ends_with("--boundary-1--\r\n"));

        let without =
            build_multipart_body("boundary-2", "a.bin", "application/octet-stream", &[], None);
        let text = String::from_utf8(without).unwrap();
        assert!(!text.contains("name=\"chat_id\""));
        assert!(text.ends_with("--boundary-2--\r\n"));
    }

    #[test]
    fn filename_and_content_type_validation_blocks_injection() {
        assert_eq!(validate_filename("a\"b\\c.txt").unwrap(), "a\\\"b\\\\c.txt");
        assert!(validate_filename("  ").is_err());
        assert!(validate_filename("a\r\nb").is_err());
        assert_eq!(
            normalize_content_type("").unwrap(),
            "application/octet-stream"
        );
        assert_eq!(normalize_content_type("image/png").unwrap(), "image/png");
        assert!(normalize_content_type("image/png\r\nX: y").is_err());
        assert!(normalize_content_type("png").is_err());
        assert_eq!(
            normalize_chat_id(Some(" chat-1 ".into())).unwrap(),
            Some("chat-1".into())
        );
        assert_eq!(normalize_chat_id(Some("  ".into())).unwrap(), None);
        assert!(normalize_chat_id(Some("chat\n1".into())).is_err());
        let boundary =
            generate_boundary(b"payload", "a.txt", "text/plain", Some("chat-1")).unwrap();
        assert!(boundary.starts_with("----myrm-mobile-"));
        assert!(!boundary.contains(['\r', '\n', '"']));
    }
}
