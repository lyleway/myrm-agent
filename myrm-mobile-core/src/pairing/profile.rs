//! Host profiles and the four remote-access channels.

use url::{Host, Url};

use crate::error::CoreError;
use crate::protocol::request::normalize_origin;

#[derive(Debug, Clone, Copy, PartialEq, Eq, uniffi::Enum)]
pub enum MobileChannel {
    Lan,
    Tailscale,
    PublicTunnel,
    SelfHostedRelay,
}

/// A host-supplied project identifier and display label. The core never receives a host filesystem path.
#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct RegisteredProject {
    pub id: String,
    pub name: String,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct HostProfile {
    pub profile_id: String,
    /// Origin only: `https://host[:port]` or `http://host[:port]`, without path, query or fragment.
    pub base_url: String,
    pub channel: MobileChannel,
    pub relay_device_id: Option<String>,
    pub registered_projects: Vec<RegisteredProject>,
}

#[derive(Debug, Clone)]
pub(crate) struct NormalizedProfile {
    pub profile_id: String,
    pub origin: Url,
    pub origin_text: String,
    pub host: String,
    pub scheme: String,
    pub channel: MobileChannel,
    pub relay_device_id: Option<String>,
    pub registered_projects: Vec<RegisteredProject>,
}

impl NormalizedProfile {
    pub(crate) fn validate(profile: HostProfile) -> Result<Self, CoreError> {
        validate_profile_id(&profile.profile_id)?;
        let (origin, origin_text) = normalize_origin(&profile.base_url)?;
        let host = origin
            .host_str()
            .map(str::to_ascii_lowercase)
            .ok_or_else(|| CoreError::InvalidProfile {
                detail: "base_url needs a host".to_string(),
            })?;
        let scheme = origin.scheme().to_string();
        match profile.channel {
            MobileChannel::SelfHostedRelay => {
                let device = profile.relay_device_id.as_deref().ok_or_else(|| {
                    CoreError::InvalidProfile {
                        detail: "self-hosted relay profiles need a relay device id".to_string(),
                    }
                })?;
                if !is_valid_relay_device_id(device) {
                    return Err(CoreError::InvalidProfile {
                        detail: "relay device id must be 22-64 base64url characters".to_string(),
                    });
                }
                if scheme != "https" {
                    return Err(CoreError::InvalidProfile {
                        detail: "self-hosted relay profiles must use HTTPS".to_string(),
                    });
                }
            }
            MobileChannel::PublicTunnel => {
                if profile.relay_device_id.is_some() {
                    return Err(CoreError::InvalidProfile {
                        detail: "only relay profiles carry a relay device id".to_string(),
                    });
                }
                if scheme != "https" {
                    return Err(CoreError::InvalidProfile {
                        detail: "public tunnel profiles must use HTTPS".to_string(),
                    });
                }
            }
            MobileChannel::Lan | MobileChannel::Tailscale => {
                if profile.relay_device_id.is_some() {
                    return Err(CoreError::InvalidProfile {
                        detail: "only relay profiles carry a relay device id".to_string(),
                    });
                }
            }
        }
        validate_projects(&profile.registered_projects)?;
        Ok(Self {
            profile_id: profile.profile_id,
            origin,
            origin_text,
            host,
            scheme,
            channel: profile.channel,
            relay_device_id: profile.relay_device_id,
            registered_projects: profile.registered_projects,
        })
    }

    pub(crate) fn profile(&self) -> HostProfile {
        HostProfile {
            profile_id: self.profile_id.clone(),
            base_url: self.origin_text.clone(),
            channel: self.channel,
            relay_device_id: self.relay_device_id.clone(),
            registered_projects: self.registered_projects.clone(),
        }
    }
}

pub(crate) fn validate_profile_id(profile_id: &str) -> Result<(), CoreError> {
    let valid = !profile_id.is_empty()
        && profile_id.len() <= 64
        && profile_id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'));
    if !valid {
        return Err(CoreError::InvalidProfile {
            detail: "profile_id must be 1-64 characters of [A-Za-z0-9_-]".to_string(),
        });
    }
    Ok(())
}

fn validate_projects(projects: &[RegisteredProject]) -> Result<(), CoreError> {
    if projects.len() > 200 {
        return Err(CoreError::InvalidProfile {
            detail: "too many registered projects".to_string(),
        });
    }
    let mut seen = std::collections::HashSet::new();
    for project in projects {
        let id_ok = !project.id.is_empty()
            && project.id.len() <= 128
            && !project
                .id
                .chars()
                .any(|ch| ch.is_control() || matches!(ch, '/' | '\\'));
        let name_ok = !project.name.trim().is_empty()
            && project.name.chars().count() <= 200
            && !project.name.chars().any(char::is_control);
        if !id_ok || !name_ok {
            return Err(CoreError::InvalidProfile {
                detail: "invalid registered project entry".to_string(),
            });
        }
        if !seen.insert(project.id.as_str()) {
            return Err(CoreError::InvalidProfile {
                detail: "duplicate registered project id".to_string(),
            });
        }
    }
    Ok(())
}

pub(crate) fn is_valid_relay_device_id(device: &str) -> bool {
    (22..=64).contains(&device.len())
        && device
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
}

/// Catch-all channel inference from the host alone; relay paths override this with `SelfHostedRelay`.
pub(crate) fn classify_channel(origin: &Url) -> MobileChannel {
    match origin.host() {
        Some(Host::Ipv4(ip)) => {
            let octets = ip.octets();
            if octets[0] == 100 && (64..128).contains(&octets[1]) {
                MobileChannel::Tailscale
            } else if ip.is_loopback() || ip.is_private() || ip.is_link_local() {
                MobileChannel::Lan
            } else {
                MobileChannel::PublicTunnel
            }
        }
        Some(Host::Ipv6(ip)) => {
            let segments = ip.segments();
            if segments[0] == 0xfd7a && segments[1] == 0x115c && segments[2] == 0xa1e0 {
                MobileChannel::Tailscale
            } else if ip.is_loopback()
                || (segments[0] & 0xfe00) == 0xfc00
                || (segments[0] & 0xffc0) == 0xfe80
            {
                MobileChannel::Lan
            } else {
                MobileChannel::PublicTunnel
            }
        }
        Some(Host::Domain(domain)) => {
            let domain = domain.trim_end_matches('.').to_ascii_lowercase();
            if domain == "localhost" || domain.ends_with(".local") || !domain.contains('.') {
                MobileChannel::Lan
            } else if domain.ends_with(".ts.net") {
                MobileChannel::Tailscale
            } else {
                MobileChannel::PublicTunnel
            }
        }
        None => MobileChannel::PublicTunnel,
    }
}
