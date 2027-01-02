//! Profile validation, host credential injection and relay landing validation.

mod common;

use common::MemoryCredentialStore;
use myrm_mobile_core::crypto::{b64url_encode, generate_keypair};
use myrm_mobile_core::pairing::MobileChannel;
use myrm_mobile_core::protocol::http::{HttpHeader, HttpResponse};
use myrm_mobile_core::{encode_desktop_public_key, HostProfile, MobileClient, RegisteredProject};
use serde_json::json;

const DEVICE: &str = "abcdefghijklmnopqrstuv";

fn desktop_key() -> String {
    let (public, _) = generate_keypair().unwrap();
    encode_desktop_public_key(&public).unwrap()
}

fn pair_token() -> String {
    let body = json!({"chat_id": "c1", "purpose": "mobile_hub", "exp": 1_800_000_000i64, "iat": 1_799_996_400i64, "jti": "j-1"});
    format!(
        "{}.signature",
        b64url_encode(serde_json::to_vec(&body).unwrap().as_slice())
    )
}

fn header(name: &str, value: &str) -> HttpHeader {
    HttpHeader {
        name: name.to_string(),
        value: value.to_string(),
    }
}

fn relay_profile(device: &str) -> HostProfile {
    HostProfile {
        profile_id: "host-a".to_string(),
        base_url: "https://relay.example".to_string(),
        channel: MobileChannel::SelfHostedRelay,
        relay_device_id: Some(device.to_string()),
        registered_projects: vec![RegisteredProject {
            id: "proj-1".to_string(),
            name: "Demo".to_string(),
        }],
    }
}

#[test]
fn profiles_validate_channels_relay_ids_and_project_registry() {
    let device = DEVICE.to_string();
    let store = MemoryCredentialStore::new();
    let valid = relay_profile(&device);
    let client = MobileClient::new(valid.clone(), Box::new(store.clone())).unwrap();
    assert_eq!(client.profile(), valid);
    assert_eq!(client.registered_projects().len(), 1);
    assert!(matches!(
        client.prepare_request(
            "GET".to_string(),
            format!("/d/{DEVICE}/mobile"),
            None,
            vec![]
        ),
        Err(myrm_mobile_core::CoreError::InvalidRequest { .. })
    ));
    assert!(matches!(
        client.prepare_request("GET".to_string(), "/mobile".to_string(), None, vec![]),
        Err(myrm_mobile_core::CoreError::MissingSession)
    ));

    let bad_profiles = [
        HostProfile {
            profile_id: "bad id".into(),
            base_url: "https://relay.example".into(),
            channel: MobileChannel::SelfHostedRelay,
            relay_device_id: Some(device.clone()),
            registered_projects: vec![],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "https://relay.example/path".into(),
            channel: MobileChannel::SelfHostedRelay,
            relay_device_id: Some(device.clone()),
            registered_projects: vec![],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "http://relay.example".into(),
            channel: MobileChannel::SelfHostedRelay,
            relay_device_id: Some(device.clone()),
            registered_projects: vec![],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "https://relay.example".into(),
            channel: MobileChannel::SelfHostedRelay,
            relay_device_id: None,
            registered_projects: vec![],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "https://relay.example".into(),
            channel: MobileChannel::SelfHostedRelay,
            relay_device_id: Some("short".into()),
            registered_projects: vec![],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "http://public.example".into(),
            channel: MobileChannel::PublicTunnel,
            relay_device_id: None,
            registered_projects: vec![],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "http://192.168.1.2".into(),
            channel: MobileChannel::Lan,
            relay_device_id: Some(device.clone()),
            registered_projects: vec![],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "http://192.168.1.2".into(),
            channel: MobileChannel::Lan,
            relay_device_id: None,
            registered_projects: vec![RegisteredProject {
                id: "/etc".into(),
                name: "Nope".into(),
            }],
        },
        HostProfile {
            profile_id: "p".into(),
            base_url: "http://192.168.1.2".into(),
            channel: MobileChannel::Lan,
            relay_device_id: None,
            registered_projects: vec![
                RegisteredProject {
                    id: "dup".into(),
                    name: "One".into(),
                },
                RegisteredProject {
                    id: "dup".into(),
                    name: "Two".into(),
                },
            ],
        },
    ];
    for profile in bad_profiles {
        assert!(MobileClient::new(profile, Box::new(store.clone())).is_err());
    }
}

#[test]
fn adopting_a_link_uses_the_host_credential_store_and_never_files_secrets() {
    let key = desktop_key();
    let token = pair_token();
    let store = MemoryCredentialStore::new();
    let client = MobileClient::new(relay_profile(DEVICE), Box::new(store.clone())).unwrap();
    let link = format!("https://relay.example/d/{DEVICE}/mobile/status/c1#e2ee={key}&pair={token}");
    let info = client.adopt_pairing_link(link).unwrap();
    assert_eq!(info.target_path, "/mobile/status/c1");
    assert_eq!(
        store
            .get("myrm-mobile-core:host-a:desktop_public_key")
            .as_deref(),
        Some(key.as_str())
    );
    assert_eq!(
        store.get("myrm-mobile-core:host-a:pair_token").as_deref(),
        Some(token.as_str())
    );
    let state = client.session_state().unwrap();
    assert!(!state.established);
    assert_eq!(state.server_public_key_b64.as_deref(), Some(key.as_str()));
    assert_eq!(
        client.pair_token_claims().unwrap().purpose.as_deref(),
        Some("mobile_hub")
    );

    client.store_pair_token(Some("fresh".to_string()));
    assert_eq!(
        store.get("myrm-mobile-core:host-a:pair_token").as_deref(),
        Some("fresh")
    );
    client.store_pair_token(None);
    assert!(!store.contains("myrm-mobile-core:host-a:pair_token"));
    assert_eq!(client.pair_token_claims(), None);

    let wrong_device =
        format!("https://relay.example/d/zyxwvutsrqponmlkjihgfe/mobile#e2ee={key}&pair={token}");
    assert!(client.adopt_pairing_link(wrong_device).is_err());
    let wrong_host = format!("https://other.example/d/{DEVICE}/mobile#e2ee={key}&pair={token}");
    assert!(client.adopt_pairing_link(wrong_host).is_err());
    let lan_client = MobileClient::new(
        HostProfile {
            profile_id: "lan".into(),
            base_url: "http://192.168.1.2:8080".into(),
            channel: MobileChannel::Lan,
            relay_device_id: None,
            registered_projects: vec![],
        },
        Box::new(store.clone()),
    )
    .unwrap();
    assert!(lan_client
        .adopt_pairing_link("https://relay.example/mobile".to_string())
        .is_err());
    let reloaded = MobileClient::new(relay_profile(DEVICE), Box::new(store.clone())).unwrap();
    assert_eq!(
        reloaded
            .session_state()
            .unwrap()
            .server_public_key_b64
            .as_deref(),
        Some(key.as_str())
    );
}

#[test]
fn adopting_a_new_desktop_key_discards_a_stale_pending_handshake() {
    let store = MemoryCredentialStore::new();
    let lan_profile = HostProfile {
        profile_id: "lan".into(),
        base_url: "http://192.168.1.2:8080".into(),
        channel: MobileChannel::Lan,
        relay_device_id: None,
        registered_projects: vec![],
    };
    let client = MobileClient::new(lan_profile, Box::new(store)).unwrap();
    let first_key = desktop_key();
    let first_link = format!(
        "http://192.168.1.2:8080/mobile#e2ee={first_key}&pair={}",
        pair_token()
    );
    client.adopt_pairing_link(first_link).unwrap();
    let pending = client.begin_handshake().unwrap();
    assert!(pending.is_leader());
    let pending_attempt = pending.attempt();
    let old_request = pending_attempt.request().unwrap();

    let second_key = desktop_key();
    let second_link = format!(
        "http://192.168.1.2:8080/mobile#e2ee={second_key}&pair={}",
        pair_token()
    );
    client.adopt_pairing_link(second_link).unwrap();
    let fresh = client.begin_handshake().unwrap();
    assert!(fresh.is_leader());
    assert_ne!(pending.attempt_id(), fresh.attempt_id());
    assert!(!std::sync::Arc::ptr_eq(&pending_attempt, &fresh.attempt()));
    let new_request = fresh.attempt().request().unwrap();
    assert_ne!(old_request.body, new_request.body);
    assert_eq!(
        client
            .session_state()
            .unwrap()
            .server_public_key_b64
            .as_deref(),
        Some(second_key.as_str())
    );
}

#[test]
fn relay_landing_validates_redirect_and_cookie_then_stores_host_cookie() {
    let store = MemoryCredentialStore::new();
    let client = MobileClient::new(relay_profile(DEVICE), Box::new(store.clone())).unwrap();
    let cookie =
        format!("myrm_device={DEVICE}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax; Secure");
    let ok = HttpResponse {
        status: 302,
        headers: vec![
            header("location", "/mobile/status/c1?view=live"),
            header("set-cookie", &cookie),
        ],
        body: Vec::new(),
    };
    let result = client.validate_relay_landing(ok).unwrap();
    assert_eq!(result.origin, "https://relay.example");
    assert_eq!(result.location, "/mobile/status/c1?view=live");
    assert_eq!(result.cookie_host, "relay.example");

    let bad_responses = [
        HttpResponse { status: 200, headers: vec![header("location", "/mobile"), header("set-cookie", &cookie)], body: vec![] },
        HttpResponse { status: 302, headers: vec![header("location", "//evil.example/x"), header("set-cookie", &cookie)], body: vec![] },
        HttpResponse { status: 302, headers: vec![header("location", "https://evil.example/x"), header("set-cookie", &cookie)], body: vec![] },
        HttpResponse { status: 302, headers: vec![header("location", "/\\evil"), header("set-cookie", &cookie)], body: vec![] },
        HttpResponse { status: 302, headers: vec![header("location", "/mobile")], body: vec![] },
        HttpResponse {
            status: 302,
            headers: vec![
                header("location", "/mobile"),
                header("set-cookie", "myrm_device=zyxwvutsrqponmlkjihgfe; Path=/; HttpOnly; SameSite=Lax; Secure"),
            ],
            body: vec![],
        },
        HttpResponse {
            status: 302,
            headers: vec![header("location", "/mobile"), header("set-cookie", &format!("myrm_device={DEVICE}; Path=/; HttpOnly; SameSite=Lax"))],
            body: vec![],
        },
        HttpResponse {
            status: 302,
            headers: vec![header("location", "/mobile"), header("set-cookie", &format!("myrm_device={DEVICE}; Path=/; SameSite=Lax; Secure"))],
            body: vec![],
        },
        HttpResponse {
            status: 302,
            headers: vec![header("location", "/mobile"), header("set-cookie", &format!("myrm_device={DEVICE}; Path=/app; HttpOnly; SameSite=Lax; Secure"))],
            body: vec![],
        },
        HttpResponse {
            status: 302,
            headers: vec![header("location", "/mobile"), header("set-cookie", &format!("myrm_device={DEVICE}; Domain=evil.example; Path=/; HttpOnly; SameSite=Lax; Secure"))],
            body: vec![],
        },
        HttpResponse {
            status: 302,
            headers: vec![
                header("location", "/mobile"),
                header("set-cookie", &cookie),
                header("set-cookie", &cookie),
            ],
            body: vec![],
        },
    ];
    for response in bad_responses {
        assert!(client.validate_relay_landing(response).is_err());
    }
    let lan = MobileClient::new(
        HostProfile {
            profile_id: "lan".into(),
            base_url: "http://192.168.1.2:8080".into(),
            channel: MobileChannel::Lan,
            relay_device_id: None,
            registered_projects: vec![],
        },
        Box::new(store),
    )
    .unwrap();
    assert!(lan
        .validate_relay_landing(HttpResponse {
            status: 302,
            headers: vec![header("location", "/mobile"), header("set-cookie", &cookie)],
            body: vec![],
        })
        .is_err());
}
