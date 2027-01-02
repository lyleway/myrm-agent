//! Cloud SaaS bearer profile validation, credential isolation and direct request construction.

mod common;

use common::MemoryCredentialStore;
use myrm_mobile_core::pairing::MobileChannel;
use myrm_mobile_core::protocol::http::HttpHeader;
use myrm_mobile_core::{
    CloudClient, CloudHostProfile, CoreError, CredentialStore, HostProfile, MobileClient,
};

const CLOUD_TOKEN: &str = "cloud.token-value_123";
const PAIR_TOKEN: &str = "pair-secret-token";

fn cloud_profile(profile_id: &str) -> CloudHostProfile {
    CloudHostProfile {
        profile_id: profile_id.into(),
        control_plane_base_url: "https://cp.example".into(),
    }
}

fn self_hosted_profile(profile_id: &str) -> HostProfile {
    HostProfile {
        profile_id: profile_id.into(),
        base_url: "http://192.168.1.2:8080".into(),
        channel: MobileChannel::Lan,
        relay_device_id: None,
        registered_projects: vec![],
    }
}

fn cloud_client(store: &MemoryCredentialStore) -> std::sync::Arc<CloudClient> {
    CloudClient::new(cloud_profile("shared"), Box::new(store.clone())).unwrap()
}

fn header<'a>(headers: &'a [HttpHeader], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|header| header.name.eq_ignore_ascii_case(name))
        .map(|header| header.value.as_str())
}

#[test]
fn cloud_profile_requires_https_origin_and_derives_proxy_api_base() {
    let store = MemoryCredentialStore::new();
    let client = CloudClient::new(
        CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "https://cp.example/".into(),
        },
        Box::new(store.clone()),
    )
    .unwrap();
    assert_eq!(client.api_base_url(), "https://cp.example/proxy/me/api/v1");
    assert_eq!(
        client.profile().control_plane_base_url,
        "https://cp.example"
    );
    assert!(!client.has_bearer_token());

    let bad_profiles = [
        CloudHostProfile {
            profile_id: "bad id".into(),
            control_plane_base_url: "https://cp.example".into(),
        },
        CloudHostProfile {
            profile_id: "".into(),
            control_plane_base_url: "https://cp.example".into(),
        },
        CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "http://cp.example".into(),
        },
        CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "https://cp.example/proxy/me".into(),
        },
        CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "https://user:pass@cp.example".into(),
        },
        CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "https://cp.example?x=1".into(),
        },
    ];
    for profile in bad_profiles {
        assert!(
            CloudClient::new(profile, Box::new(store.clone())).is_err(),
            "invalid cloud profile must be refused"
        );
    }
}

#[test]
fn cloud_token_storage_is_namespaced_and_isolated_from_self_hosted_pairing() {
    let store = MemoryCredentialStore::new();
    let cloud = cloud_client(&store);
    cloud.store_bearer_token(CLOUD_TOKEN.to_string()).unwrap();
    assert!(cloud.has_bearer_token());
    assert_eq!(
        store
            .get("myrm-mobile-core:cloud:shared:bearer_token")
            .as_deref(),
        Some(CLOUD_TOKEN)
    );
    assert!(!store.contains("myrm-mobile-core:shared:bearer_token"));
    assert!(!store.contains("myrm-mobile-core:shared:pair_token"));

    // Same profile id on the self-hosted path never sees the cloud bearer token and vice versa.
    let self_hosted =
        MobileClient::new(self_hosted_profile("shared"), Box::new(store.clone())).unwrap();
    self_hosted.store_pair_token(Some(PAIR_TOKEN.to_string()));
    assert_eq!(self_hosted.pair_token_claims(), None);
    assert_eq!(
        store.get("myrm-mobile-core:shared:pair_token").as_deref(),
        Some(PAIR_TOKEN)
    );
    assert_eq!(
        store
            .get("myrm-mobile-core:cloud:shared:bearer_token")
            .as_deref(),
        Some(CLOUD_TOKEN)
    );

    // A fresh cloud client reloads only the cloud namespace.
    let reloaded = cloud_client(&store);
    assert!(reloaded.has_bearer_token());
    let spec = reloaded
        .prepare_request("GET".into(), "/api/v1/chats".into(), None, vec![])
        .unwrap();
    assert_eq!(
        header(&spec.headers, "Authorization"),
        Some(format!("Bearer {CLOUD_TOKEN}").as_str())
    );
    assert_eq!(header(&spec.headers, "X-E2EE-Session"), None);
    assert_eq!(header(&spec.headers, "X-E2EE-Pair-Token"), None);
    assert_eq!(header(&spec.headers, "Cookie"), None);
    assert!(!format!("{spec:?}").contains(PAIR_TOKEN));

    // Cloud token must not leak into the self-hosted key or cloud key be deleted by self-hosted cleanup.
    self_hosted.store_pair_token(None);
    assert_eq!(
        store
            .get("myrm-mobile-core:cloud:shared:bearer_token")
            .as_deref(),
        Some(CLOUD_TOKEN)
    );
    assert!(reloaded.has_bearer_token());
}

#[test]
fn cloud_client_builds_direct_requests_without_mixing_credentials() {
    let store = MemoryCredentialStore::new();
    let cloud = cloud_client(&store);
    cloud.store_bearer_token(CLOUD_TOKEN.to_string()).unwrap();

    let spec = cloud
        .prepare_request(
            "post".into(),
            "/api/v1/agents/agent-stream".into(),
            Some(b"{\"query\":\"hi\"}".to_vec()),
            vec![HttpHeader {
                name: "Accept".into(),
                value: "text/event-stream".into(),
            }],
        )
        .unwrap();
    assert_eq!(spec.method, "POST");
    assert_eq!(
        spec.url,
        "https://cp.example/proxy/me/api/v1/agents/agent-stream"
    );
    assert_eq!(spec.body.as_deref(), Some(b"{\"query\":\"hi\"}".as_slice()));
    assert!(!spec.follow_redirects);
    assert_eq!(
        header(&spec.headers, "Authorization"),
        Some(format!("Bearer {CLOUD_TOKEN}").as_str())
    );
    assert_eq!(
        header(&spec.headers, "Content-Type"),
        Some("application/json")
    );
    assert_eq!(header(&spec.headers, "Accept"), Some("text/event-stream"));
    for forbidden in [
        "X-E2EE-Session",
        "X-E2EE-Pair-Token",
        "Cookie",
        "myrm_device",
    ] {
        assert_eq!(header(&spec.headers, forbidden), None);
    }

    for (target, expected) in [
        (
            "/api/v1/chats?limit=5",
            "https://cp.example/proxy/me/api/v1/chats?limit=5",
        ),
        ("/chats", "https://cp.example/proxy/me/api/v1/chats"),
        (
            "/proxy/me/api/v1/chats",
            "https://cp.example/proxy/me/api/v1/chats",
        ),
    ] {
        let spec = cloud
            .prepare_request("GET".into(), target.into(), None, vec![])
            .unwrap();
        assert_eq!(spec.url, expected);
        assert_eq!(spec.method, "GET");
        assert_eq!(spec.body, None);
    }

    let custom_type = cloud
        .prepare_request(
            "PUT".into(),
            "/api/v1/files".into(),
            Some(b"raw".to_vec()),
            vec![HttpHeader {
                name: "Content-Type".into(),
                value: "application/octet-stream".into(),
            }],
        )
        .unwrap();
    assert_eq!(
        header(&custom_type.headers, "Content-Type"),
        Some("application/octet-stream")
    );

    for (method, target, body, headers) in [
        ("GET", "/api/v1/chats", Some(b"{}".to_vec()), vec![]),
        ("GET", "api/v1/chats", None, vec![]),
        ("GET", "/api/v1/../../admin", None, vec![]),
        ("GET", "/api/v1/%2e%2e/admin", None, vec![]),
        ("GET", "/api/v1/x#fragment", None, vec![]),
        (
            "GET",
            "/api/v1/chats",
            None,
            vec![HttpHeader {
                name: "Authorization".into(),
                value: "Bearer attacker".into(),
            }],
        ),
        (
            "GET",
            "/api/v1/chats",
            None,
            vec![HttpHeader {
                name: "X-E2EE-Session".into(),
                value: "s".into(),
            }],
        ),
        (
            "GET",
            "/api/v1/chats",
            None,
            vec![HttpHeader {
                name: "Cookie".into(),
                value: "myrm_device=abcdefghijklmnopqrstuv".into(),
            }],
        ),
        (
            "GET",
            "/api/v1/chats",
            None,
            vec![HttpHeader {
                name: "X-Sandbox-Api-Key".into(),
                value: "other".into(),
            }],
        ),
    ] {
        assert!(
            cloud
                .prepare_request(method.into(), target.into(), body, headers)
                .is_err(),
            "unsafe cloud request {method} {target} must be refused"
        );
    }
}

#[test]
fn cloud_token_validation_clear_and_missing_token_rules() {
    let store = MemoryCredentialStore::new();
    let cloud = cloud_client(&store);
    assert!(matches!(
        cloud.prepare_request("GET".into(), "/api/v1/chats".into(), None, vec![]),
        Err(CoreError::InvalidRequest { .. })
    ));
    for bad in ["", "   ", "bad token", "bad\r\ntoken", "tök"] {
        assert!(
            cloud.store_bearer_token(bad.to_string()).is_err(),
            "token {bad:?} must be refused"
        );
    }
    assert!(!cloud.has_bearer_token());
    cloud
        .store_bearer_token("  jwt.payload.sig  ".to_string())
        .unwrap();
    assert_eq!(
        store
            .get("myrm-mobile-core:cloud:shared:bearer_token")
            .as_deref(),
        Some("jwt.payload.sig")
    );
    cloud.clear_bearer_token();
    assert!(!cloud.has_bearer_token());
    assert!(!store.contains("myrm-mobile-core:cloud:shared:bearer_token"));

    // A corrupted stored token is ignored at construction rather than failing the profile.
    store.save(
        "myrm-mobile-core:cloud:shared:bearer_token".to_string(),
        "invalid token".to_string(),
    );
    assert!(!cloud_client(&store).has_bearer_token());
}
