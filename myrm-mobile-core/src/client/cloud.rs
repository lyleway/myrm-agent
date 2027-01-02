//! Cloud SaaS bearer client: direct HTTPS calls to `<control-plane>/proxy/me/api/v1`.
//!
//! This client is deliberately separate from `MobileClient`: it stores its token under
//! `myrm-mobile-core:cloud:<profile_id>:bearer_token`, never reads pairing credentials, never emits E2EE headers or
//! relay cookies, and rejects caller-supplied Authorization headers so the two authentication modes cannot mix.

use std::sync::{Arc, Mutex};

use crate::client::core::lock;
use crate::error::CoreError;
use crate::pairing::cloud::{resolve_cloud_target, CloudHostProfile, NormalizedCloudProfile};
use crate::pairing::credentials::{cloud_credential_key, CredentialStore, KEY_CLOUD_BEARER_TOKEN};
use crate::protocol::constants::is_body_method;
use crate::protocol::http::{validate_extra_headers, HttpHeader, HttpRequestSpec};
use crate::protocol::request::normalize_method;

const MAX_BEARER_TOKEN_LEN: usize = 8192;

struct CloudState {
    bearer_token: Option<String>,
}

/// Host-facing cloud client. Requests carry only the stored bearer token plus caller headers.
#[derive(uniffi::Object)]
pub struct CloudClient {
    profile: NormalizedCloudProfile,
    credentials: Box<dyn CredentialStore>,
    state: Mutex<CloudState>,
}

#[uniffi::export]
impl CloudClient {
    #[uniffi::constructor]
    pub fn new(
        profile: CloudHostProfile,
        credentials: Box<dyn CredentialStore>,
    ) -> Result<Arc<Self>, CoreError> {
        let normalized = NormalizedCloudProfile::validate(profile)?;
        let stored = credentials
            .load(cloud_credential_key(
                &normalized.profile_id,
                KEY_CLOUD_BEARER_TOKEN,
            ))
            .and_then(|token| sanitize_bearer_token(&token).ok());
        Ok(Arc::new(Self {
            profile: normalized,
            credentials,
            state: Mutex::new(CloudState {
                bearer_token: stored,
            }),
        }))
    }

    pub fn profile(&self) -> CloudHostProfile {
        self.profile.profile()
    }

    /// Canonical API base URL (`https://<control-plane>/proxy/me/api/v1`).
    pub fn api_base_url(&self) -> String {
        self.profile.api_base_url()
    }

    pub fn store_bearer_token(&self, token: String) -> Result<(), CoreError> {
        let token = sanitize_bearer_token(&token)?;
        self.credentials.save(
            cloud_credential_key(&self.profile.profile_id, KEY_CLOUD_BEARER_TOKEN),
            token.clone(),
        );
        lock(&self.state)?.bearer_token = Some(token);
        Ok(())
    }

    pub fn clear_bearer_token(&self) {
        self.credentials.delete(cloud_credential_key(
            &self.profile.profile_id,
            KEY_CLOUD_BEARER_TOKEN,
        ));
        if let Ok(mut state) = self.state.lock() {
            state.bearer_token = None;
        }
    }

    pub fn has_bearer_token(&self) -> bool {
        self.state
            .lock()
            .map(|state| state.bearer_token.is_some())
            .unwrap_or(false)
    }

    /// Builds one direct HTTPS request; no E2EE framing, handshake session or relay cookie is involved.
    pub fn prepare_request(
        &self,
        method: String,
        target: String,
        body: Option<Vec<u8>>,
        extra_headers: Vec<HttpHeader>,
    ) -> Result<HttpRequestSpec, CoreError> {
        let method = normalize_method(&method)?;
        if body.is_some() && !is_body_method(&method) {
            return Err(CoreError::InvalidRequest {
                detail: "only POST, PUT and PATCH may carry a body".to_string(),
            });
        }
        let headers = validate_extra_headers(&extra_headers)?;
        for header in &headers {
            if header.name.eq_ignore_ascii_case("authorization")
                || header.name.eq_ignore_ascii_case("x-sandbox-api-key")
            {
                return Err(CoreError::InvalidHeader {
                    detail: format!("header {} is managed by the cloud client", header.name),
                });
            }
        }
        let token = self.require_bearer_token()?;
        let url = resolve_cloud_target(&self.profile, &target)?;
        let mut request_headers = headers;
        if body.is_some()
            && !request_headers
                .iter()
                .any(|header| header.name.eq_ignore_ascii_case("content-type"))
        {
            request_headers.push(HttpHeader {
                name: "Content-Type".to_string(),
                value: "application/json".to_string(),
            });
        }
        request_headers.push(HttpHeader {
            name: "Authorization".to_string(),
            value: format!("Bearer {token}"),
        });
        Ok(HttpRequestSpec {
            method,
            url,
            headers: request_headers,
            body,
            follow_redirects: false,
        })
    }

    /// Builds a direct HTTPS multipart upload for `/proxy/me/api/v1/files/upload`, preserving the multipart
    /// content type that the sealed self-hosted E2EE transport cannot carry to FastAPI `Form(...)` routes.
    pub fn prepare_attachment_upload_request(
        &self,
        filename: String,
        content_type: String,
        content: Vec<u8>,
        chat_id: Option<String>,
    ) -> Result<HttpRequestSpec, CoreError> {
        let parts = crate::client::attachments::build_attachment_upload_parts(
            filename,
            content_type,
            content,
            chat_id,
        )?;
        let token = self.require_bearer_token()?;
        let url = resolve_cloud_target(
            &self.profile,
            crate::protocol::constants::ATTACHMENT_UPLOAD_PATH,
        )?;
        let headers = vec![
            HttpHeader {
                name: "Accept".to_string(),
                value: "application/json".to_string(),
            },
            HttpHeader {
                name: "Content-Type".to_string(),
                value: format!("multipart/form-data; boundary={}", parts.boundary),
            },
            HttpHeader {
                name: "Authorization".to_string(),
                value: format!("Bearer {token}"),
            },
        ];
        Ok(HttpRequestSpec {
            method: "POST".to_string(),
            url,
            headers,
            body: Some(parts.body),
            follow_redirects: false,
        })
    }

    fn require_bearer_token(&self) -> Result<String, CoreError> {
        lock(&self.state)?
            .bearer_token
            .clone()
            .ok_or_else(|| CoreError::InvalidRequest {
                detail: "cloud bearer token is not configured for this profile".to_string(),
            })
    }
}

fn sanitize_bearer_token(token: &str) -> Result<String, CoreError> {
    let trimmed = token.trim();
    if trimmed.is_empty() {
        return Err(CoreError::InvalidRequest {
            detail: "cloud bearer token must not be empty".to_string(),
        });
    }
    if trimmed.len() > MAX_BEARER_TOKEN_LEN
        || !trimmed.bytes().all(|byte| {
            byte.is_ascii_alphanumeric()
                || matches!(byte, b'-' | b'.' | b'_' | b'~' | b'+' | b'/' | b'=')
        })
    {
        return Err(CoreError::InvalidRequest {
            detail: "cloud bearer token contains invalid characters".to_string(),
        });
    }
    Ok(trimmed.to_string())
}
