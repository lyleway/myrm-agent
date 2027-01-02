//! Cloud SaaS profile validation and `/proxy/me/api/v1` target mapping.
//!
//! Cloud clients authenticate with a control-plane bearer token over HTTPS and never use the self-hosted E2EE
//! pairing, relay cookie or handshake paths.

use url::Url;

use crate::error::CoreError;
use crate::pairing::profile::validate_profile_id;
use crate::protocol::request::{build_target, normalize_origin, percent_decode_path};

pub const CLOUD_PROXY_PREFIX: &str = "/proxy/me";
pub const CLOUD_API_PREFIX: &str = "/proxy/me/api/v1";

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct CloudHostProfile {
    pub profile_id: String,
    /// Control-plane origin (`https://cp.example`), without path, query or fragment.
    pub control_plane_base_url: String,
}

#[derive(Debug, Clone)]
pub(crate) struct NormalizedCloudProfile {
    pub profile_id: String,
    pub origin: Url,
    pub origin_text: String,
}

impl NormalizedCloudProfile {
    pub(crate) fn validate(profile: CloudHostProfile) -> Result<Self, CoreError> {
        validate_profile_id(&profile.profile_id)?;
        let (origin, origin_text) = normalize_origin(&profile.control_plane_base_url)?;
        if origin.scheme() != "https" {
            return Err(CoreError::InvalidProfile {
                detail: "cloud profiles must use HTTPS to protect bearer credentials".to_string(),
            });
        }
        Ok(Self {
            profile_id: profile.profile_id,
            origin,
            origin_text,
        })
    }

    pub(crate) fn profile(&self) -> CloudHostProfile {
        CloudHostProfile {
            profile_id: self.profile_id.clone(),
            control_plane_base_url: self.origin_text.clone(),
        }
    }

    pub(crate) fn api_base_url(&self) -> String {
        format!("{}{}", self.origin_text, CLOUD_API_PREFIX)
    }
}

/// Resolve a host API target against the control-plane origin and enforce the `/proxy/me/api/v1` boundary.
///
/// Hosts may pass either the same `/api/v1/...` paths used with `MobileClient`, API-relative paths such as
/// `/chats/...`, or an explicit `/proxy/me/api/v1/...` path. Dot segments (including percent-encoded ones) are
/// refused after decoding so a target cannot escape the proxy prefix.
pub(crate) fn resolve_cloud_target(
    profile: &NormalizedCloudProfile,
    target: &str,
) -> Result<String, CoreError> {
    let prefixed = cloud_target_path(target)?;
    let (url, decoded_path) = build_target(&profile.origin, &profile.origin_text, &prefixed)?;
    let parsed = Url::parse(&url).map_err(|_| CoreError::InvalidRequest {
        detail: "cloud request target is not a valid URL".to_string(),
    })?;
    let final_decoded = percent_decode_path(parsed.path())?;
    let inside_boundary = final_decoded == CLOUD_API_PREFIX
        || final_decoded.starts_with(&format!("{CLOUD_API_PREFIX}/"));
    let has_dot_segment = final_decoded
        .split('/')
        .any(|segment| segment == "." || segment == "..");
    if !inside_boundary
        || has_dot_segment
        || final_decoded.contains('\\')
        || final_decoded.chars().any(char::is_control)
        || final_decoded != decoded_path
    {
        return Err(CoreError::InvalidRequest {
            detail: "cloud request target escapes /proxy/me/api/v1".to_string(),
        });
    }
    Ok(url)
}

fn cloud_target_path(target: &str) -> Result<String, CoreError> {
    if !target.starts_with('/') || target.starts_with("//") || target.contains('\\') {
        return Err(CoreError::InvalidRequest {
            detail: "cloud request target must be a single-slash origin-relative path".to_string(),
        });
    }
    if target.contains('#') || target.chars().any(char::is_control) {
        return Err(CoreError::InvalidRequest {
            detail: "cloud request target contains an invalid character".to_string(),
        });
    }
    if target == CLOUD_PROXY_PREFIX
        || target.starts_with(&format!("{CLOUD_PROXY_PREFIX}/"))
        || target.starts_with(&format!("{CLOUD_PROXY_PREFIX}?"))
    {
        return Ok(target.to_string());
    }
    if target == "/api/v1" || target.starts_with("/api/v1/") || target.starts_with("/api/v1?") {
        return Ok(format!("{CLOUD_PROXY_PREFIX}{target}"));
    }
    Ok(format!("{CLOUD_API_PREFIX}{target}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cloud_origin_validation_requires_https_origin_only() {
        let validate = |base_url: &str| {
            NormalizedCloudProfile::validate(CloudHostProfile {
                profile_id: "cloud-1".into(),
                control_plane_base_url: base_url.into(),
            })
        };
        assert_eq!(
            validate("https://cp.example").unwrap().api_base_url(),
            "https://cp.example/proxy/me/api/v1"
        );
        assert!(validate("http://cp.example").is_err());
        assert!(validate("https://cp.example/other").is_err());
        assert!(validate("https://user:pass@cp.example").is_err());
        assert!(validate("https://cp.example?x=1").is_err());
    }

    #[test]
    fn cloud_target_mapping_enforces_prefix_and_rejects_escapes() {
        let profile = NormalizedCloudProfile::validate(CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "https://cp.example".into(),
        })
        .unwrap();
        assert_eq!(
            resolve_cloud_target(&profile, "/api/v1/chats?limit=5").unwrap(),
            "https://cp.example/proxy/me/api/v1/chats?limit=5"
        );
        assert_eq!(
            resolve_cloud_target(&profile, "/chats").unwrap(),
            "https://cp.example/proxy/me/api/v1/chats"
        );
        assert_eq!(
            resolve_cloud_target(&profile, "/proxy/me/api/v1/chats").unwrap(),
            "https://cp.example/proxy/me/api/v1/chats"
        );
        for bad in [
            "api/v1/chats",
            "//evil.example/api/v1",
            "/api/v1/../../admin",
            "/api/v1/%2e%2e/admin",
            "/api/v1/a%5Cb",
            "/api/v1/x#fragment",
            "/api/v1/x\r\n",
        ] {
            assert!(
                resolve_cloud_target(&profile, bad).is_err(),
                "target {bad:?} must be refused"
            );
        }
    }
}
