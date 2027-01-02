//! Self-hosted relay landing: validate the 302, its routing cookie and keep a per-host cookie jar.

use std::collections::HashMap;

use url::Url;

use crate::error::CoreError;
use crate::pairing::profile::{is_valid_relay_device_id, MobileChannel, NormalizedProfile};
use crate::protocol::http::{header_value, HttpHeader, HttpResponse};

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct RelayLandingResult {
    pub origin: String,
    /// Same-origin relative Location the landing redirects to (path and query, no fragment).
    pub location: String,
    pub cookie_host: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct RoutingCookie {
    pub host: String,
    pub value: String,
    pub secure: bool,
}

/// In-memory routing cookies isolated by host; a cookie set for one host is never presented to another.
#[derive(Debug, Default)]
pub(crate) struct RoutingCookieJar {
    cookies: HashMap<String, RoutingCookie>,
}

impl RoutingCookieJar {
    /// A relay profile already names its device id; seed that host's routing cookie so a restarted app can call APIs
    /// without re-running the landing redirect, still isolated to this profile's host.
    pub(crate) fn seeded_for(profile: &NormalizedProfile) -> Self {
        let mut jar = Self::default();
        if profile.channel == MobileChannel::SelfHostedRelay {
            if let Some(device) = &profile.relay_device_id {
                jar.set(RoutingCookie {
                    host: profile.host.clone(),
                    value: device.clone(),
                    secure: profile.scheme == "https",
                });
            }
        }
        jar
    }

    pub(crate) fn set(&mut self, cookie: RoutingCookie) {
        self.cookies.insert(cookie.host.clone(), cookie);
    }

    pub(crate) fn header_for(&self, host: &str, scheme: &str) -> Option<String> {
        let cookie = self.cookies.get(&host.to_ascii_lowercase())?;
        if cookie.secure && scheme != "https" {
            return None;
        }
        Some(format!("myrm_device={}", cookie.value))
    }
}

/// Validate a relay's `/d/<device>` landing answer and return its cookie for the profile's host.
pub(crate) fn validate_relay_landing(
    profile: &NormalizedProfile,
    response: &HttpResponse,
) -> Result<(RelayLandingResult, RoutingCookie), CoreError> {
    let device = profile
        .relay_device_id
        .as_deref()
        .ok_or_else(|| CoreError::InvalidLanding {
            detail: "host profile is not a self-hosted relay".to_string(),
        })?;
    if response.status != 302 {
        return Err(CoreError::InvalidLanding {
            detail: format!("relay landing must answer 302, got {}", response.status),
        });
    }
    let location =
        header_value(&response.headers, "location").ok_or_else(|| CoreError::InvalidLanding {
            detail: "relay landing has no Location header".to_string(),
        })?;
    if location.is_empty()
        || !location.is_ascii()
        || location
            .chars()
            .any(|ch| ch.is_control() || ch == '\\' || ch == '#')
        || !location.starts_with('/')
        || location.starts_with("//")
    {
        return Err(CoreError::InvalidLanding {
            detail: "relay landing Location is unsafe".to_string(),
        });
    }
    let parsed = Url::parse(&format!("{}{}", profile.origin_text, location)).map_err(|_| {
        CoreError::InvalidLanding {
            detail: "relay landing Location is not a URL".to_string(),
        }
    })?;
    if parsed.scheme() != profile.origin.scheme()
        || parsed.host_str() != profile.origin.host_str()
        || parsed.port_or_known_default() != profile.origin.port_or_known_default()
    {
        return Err(CoreError::InvalidLanding {
            detail: "relay landing Location changes the host".to_string(),
        });
    }
    let cookies = relay_cookies(&response.headers)?;
    let value = cookies.ok_or_else(|| CoreError::InvalidLanding {
        detail: "relay landing did not set the myrm_device cookie".to_string(),
    })?;
    if value.value != device || !is_valid_relay_device_id(&value.value) {
        return Err(CoreError::InvalidLanding {
            detail: "relay routing cookie names another device".to_string(),
        });
    }
    if !value.path_root || !value.http_only || !value.same_site_lax {
        return Err(CoreError::InvalidLanding {
            detail: "relay routing cookie lacks Path=/, HttpOnly or SameSite=Lax".to_string(),
        });
    }
    if profile.scheme == "https" && !value.secure {
        return Err(CoreError::InvalidLanding {
            detail: "relay routing cookie over HTTPS must carry Secure".to_string(),
        });
    }
    let cookie = RoutingCookie {
        host: profile.host.clone(),
        value: value.value,
        secure: value.secure,
    };
    Ok((
        RelayLandingResult {
            origin: profile.origin_text.clone(),
            location: location.to_string(),
            cookie_host: profile.host.clone(),
        },
        cookie,
    ))
}

struct ParsedRelayCookie {
    value: String,
    path_root: bool,
    http_only: bool,
    same_site_lax: bool,
    secure: bool,
}

fn relay_cookies(headers: &[HttpHeader]) -> Result<Option<ParsedRelayCookie>, CoreError> {
    let mut found: Option<ParsedRelayCookie> = None;
    for header in headers {
        if !header.name.eq_ignore_ascii_case("set-cookie") {
            continue;
        }
        let mut parts = header.value.split(';').map(str::trim);
        let Some(pair) = parts.next() else { continue };
        let Some((name, value)) = pair.split_once('=') else {
            continue;
        };
        if name.trim() != "myrm_device" {
            continue;
        }
        if found.is_some() {
            return Err(CoreError::InvalidLanding {
                detail: "relay landing set more than one myrm_device cookie".to_string(),
            });
        }
        let mut parsed = ParsedRelayCookie {
            value: value.trim().to_string(),
            path_root: false,
            http_only: false,
            same_site_lax: false,
            secure: false,
        };
        for attribute in parts {
            if attribute.is_empty() {
                continue;
            }
            let (attr_name, attr_value) = attribute.split_once('=').unwrap_or((attribute, ""));
            let attr_name = attr_name.trim().to_ascii_lowercase();
            let attr_value = attr_value.trim();
            match attr_name.as_str() {
                "path" => parsed.path_root = attr_value == "/",
                "httponly" => parsed.http_only = true,
                "samesite" => parsed.same_site_lax = attr_value.eq_ignore_ascii_case("lax"),
                "secure" => parsed.secure = true,
                "domain" => {
                    return Err(CoreError::InvalidLanding {
                        detail: "relay routing cookie must be host-only (no Domain attribute)"
                            .to_string(),
                    });
                }
                _ => {}
            }
        }
        found = Some(parsed);
    }
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn routing_cookie_jar_isolates_hosts_and_respects_secure() {
        let mut jar = RoutingCookieJar::default();
        jar.set(RoutingCookie {
            host: "a.example".into(),
            value: "device-a".into(),
            secure: true,
        });
        assert_eq!(
            jar.header_for("a.example", "https").as_deref(),
            Some("myrm_device=device-a")
        );
        assert_eq!(jar.header_for("a.example", "http"), None);
        assert_eq!(jar.header_for("b.example", "https"), None);
        jar.set(RoutingCookie {
            host: "b.example".into(),
            value: "device-b".into(),
            secure: false,
        });
        assert_eq!(
            jar.header_for("B.example", "http").as_deref(),
            Some("myrm_device=device-b")
        );
        assert_eq!(
            jar.header_for("a.example", "https").as_deref(),
            Some("myrm_device=device-a")
        );
    }

    #[test]
    fn relay_profiles_seed_only_their_own_host_cookie() {
        let device = "abcdefghijklmnopqrstuv";
        let profile = crate::pairing::profile::NormalizedProfile::validate(
            crate::pairing::profile::HostProfile {
                profile_id: "relay".into(),
                base_url: "https://relay.example".into(),
                channel: MobileChannel::SelfHostedRelay,
                relay_device_id: Some(device.into()),
                registered_projects: vec![],
            },
        )
        .unwrap();
        let jar = RoutingCookieJar::seeded_for(&profile);
        assert_eq!(
            jar.header_for("relay.example", "https").as_deref(),
            Some("myrm_device=abcdefghijklmnopqrstuv")
        );
        assert_eq!(jar.header_for("other.example", "https"), None);
        assert_eq!(jar.header_for("relay.example", "http"), None);
        let lan = crate::pairing::profile::NormalizedProfile::validate(
            crate::pairing::profile::HostProfile {
                profile_id: "lan".into(),
                base_url: "http://192.168.1.2:8080".into(),
                channel: MobileChannel::Lan,
                relay_device_id: None,
                registered_projects: vec![],
            },
        )
        .unwrap();
        assert_eq!(
            RoutingCookieJar::seeded_for(&lan).header_for("192.168.1.2", "http"),
            None
        );
    }
}
