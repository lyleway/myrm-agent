//! Helpers shared by the loopback Python interop test binaries.

use std::sync::Arc;

use super::http_client;
use super::python_server::PythonServer;
use super::MemoryCredentialStore;
use myrm_mobile_core::crypto::{b64url_encode, generate_secret};
use myrm_mobile_core::protocol::http::HttpHeader;
use myrm_mobile_core::{HostProfile, MobileChannel, MobileClient, SessionStateDto};
use serde_json::json;

pub fn pair_token() -> String {
    let secret = generate_secret().unwrap();
    let body = json!({
        "chat_id": "chat-live",
        "purpose": "mobile_hub",
        "exp": 1_800_000_000i64,
        "iat": 1_799_996_400i64,
        "jti": b64url_encode(&secret[..8]),
    });
    format!(
        "{}.signature",
        b64url_encode(&serde_json::to_vec(&body).unwrap())
    )
}

pub fn open_client(server: &PythonServer) -> (Arc<MobileClient>, String) {
    let store = MemoryCredentialStore::new();
    let profile = HostProfile {
        profile_id: "interop".to_string(),
        base_url: server.base_url.clone(),
        channel: MobileChannel::Lan,
        relay_device_id: None,
        registered_projects: Vec::new(),
    };
    let client = MobileClient::new(profile, Box::new(store.clone())).unwrap();
    let token = pair_token();
    let link = format!(
        "{}/mobile#e2ee={}&pair={token}",
        server.base_url, server.desktop_public_key_b64
    );
    let info = client.adopt_pairing_link(link).unwrap();
    assert_eq!(info.channel, MobileChannel::Lan);
    assert_eq!(
        store.get("myrm-mobile-core:interop:pair_token").as_deref(),
        Some(token.as_str())
    );
    (client, token)
}

pub fn perform_handshake(client: &MobileClient) -> SessionStateDto {
    let ticket = client.begin_handshake().unwrap();
    assert!(ticket.is_leader());
    let attempt = ticket.attempt();
    let request = attempt.request().unwrap();
    let response = http_client::send(&request);
    assert_eq!(response.status, 200);
    attempt.complete(response).unwrap()
}

pub fn header<'a>(headers: &'a [HttpHeader], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|header| header.name.eq_ignore_ascii_case(name))
        .map(|header| header.value.as_str())
}
