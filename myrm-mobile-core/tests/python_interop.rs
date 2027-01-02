//! Real Python desktop E2EE server <-> Rust protocol core interop over loopback HTTP.

mod common;

use std::sync::Arc;

use common::http_client::{self, TestHttpStream};
use common::interop::{header, open_client, perform_handshake};
use common::python_server::PythonServer;
use myrm_mobile_core::protocol::constants::{
    E2EE_CONTENT_TYPE, E2EE_HANDSHAKE_PATH, E2EE_PAIR_HEADER, E2EE_SESSION_HEADER,
};
use myrm_mobile_core::protocol::http::{HttpHeader, HttpResponse};
use myrm_mobile_core::{
    parse_mobile_sessions_response_str, parse_turn_state_response_str, CoreError,
};
use serde_json::{json, Value};

#[test]
fn handshake_pair_token_roundtrip_and_upgrade_required() {
    let server = PythonServer::start();
    let (client, token) = open_client(&server);
    let leader = client.begin_handshake().unwrap();
    assert!(leader.is_leader());
    let follower = client.begin_handshake().unwrap();
    assert!(!follower.is_leader());
    assert_eq!(leader.attempt_id(), follower.attempt_id());
    let state = leader.attempt();
    assert!(Arc::ptr_eq(&state, &follower.attempt()));
    assert_eq!(state.attempt_id(), leader.attempt_id());
    let request = state.request().unwrap();
    assert_eq!(request.method, "POST");
    assert_eq!(request.url, server.url(E2EE_HANDSHAKE_PATH));
    assert_eq!(
        header(&request.headers, "Content-Type"),
        Some("application/json")
    );
    assert_eq!(header(&request.headers, E2EE_SESSION_HEADER), None);
    let body = String::from_utf8(request.body.clone().unwrap()).unwrap();
    let hello: Value = serde_json::from_str(&body).unwrap();
    assert_eq!(hello["type"], "e2ee_hello");
    assert_eq!(hello["version"], 2);
    assert!(hello["msg"].as_str().is_some_and(|msg| !msg.is_empty()));
    assert!(!body.contains(&server.desktop_public_key_b64));
    assert!(!body.contains(&token));
    let response = http_client::send(&request);
    assert_eq!(response.status, 200);
    let session = state.complete(response).unwrap();
    assert!(session.established);
    assert_eq!(session.generation, 1);
    assert_eq!(
        session.server_public_key_b64.as_deref(),
        Some(server.desktop_public_key_b64.as_str())
    );
    assert!(session
        .session_id_prefix
        .as_deref()
        .is_some_and(|prefix| !prefix.is_empty()));
    assert!(matches!(
        state.complete(HttpResponse {
            status: 200,
            headers: vec![],
            body: vec![]
        }),
        Err(CoreError::HandshakeAlreadyConsumed)
    ));

    let arm = http_client::send_raw("POST", &server.url("/__test/arm_426"), None);
    assert_eq!(arm.status, 200);
    let ticket = client.begin_handshake().unwrap();
    assert!(ticket.is_leader());
    let attempt = ticket.attempt();
    let response = http_client::send(&attempt.request().unwrap());
    assert_eq!(response.status, 426);
    assert!(matches!(
        attempt.complete(response),
        Err(CoreError::UpgradeRequired)
    ));
    let recovered = perform_handshake(&client);
    assert!(recovered.established);
    assert_eq!(recovered.generation, 2);
}

#[test]
fn sealed_get_post_unicode_path_and_sse_roundtrip_against_real_python_server() {
    let server = PythonServer::start();
    let (client, token) = open_client(&server);
    let session = perform_handshake(&client);
    assert!(session.established);

    let prepared = client
        .prepare_request(
            "GET".to_string(),
            "/api/v1/remote-access/mobile/sessions".to_string(),
            None,
            vec![],
        )
        .unwrap();
    let spec = prepared.request().unwrap();
    let session_header =
        header(&spec.headers, E2EE_SESSION_HEADER).expect("session header present");
    assert!(!session_header.is_empty());
    let pair_header = header(&spec.headers, E2EE_PAIR_HEADER).expect("pair header present");
    assert_ne!(pair_header, token);
    assert!(!pair_header.contains(&token));
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    assert_eq!(
        header(&response.headers, "content-type"),
        Some(E2EE_CONTENT_TYPE)
    );
    let raw_response = String::from_utf8_lossy(&response.body);
    assert!(!raw_response.contains(&token));
    assert!(!raw_response.contains("activeSessions"));
    let opened = client.open_response(&prepared, response).unwrap();
    assert_eq!(opened.kind, myrm_mobile_core::protocol::ResponseKind::Json);
    let body_text = String::from_utf8(opened.body).unwrap();
    let dto = parse_mobile_sessions_response_str(&body_text).unwrap();
    assert_eq!(dto.active_sessions.len(), 1);
    assert_eq!(dto.active_sessions[0].chat_id, "chat-live");
    let decoded: Value = serde_json::from_str(&body_text).unwrap();
    assert_eq!(
        decoded["data"]["echoPairToken"],
        Value::String(token.clone())
    );

    let payload = json!({"message": "hello", "count": 2});
    let body_bytes = serde_json::to_vec(&payload).unwrap();
    let prepared = client
        .prepare_request(
            "POST".to_string(),
            "/api/v1/echo".to_string(),
            Some(body_bytes.clone()),
            vec![HttpHeader {
                name: "Content-Type".into(),
                value: "application/json".into(),
            }],
        )
        .unwrap();
    let spec = prepared.request().unwrap();
    assert_eq!(
        header(&spec.headers, "Content-Type"),
        Some("application/e2ee+json")
    );
    let wire_body = spec.body.clone().unwrap();
    assert!(!String::from_utf8_lossy(&wire_body).contains("hello"));
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    assert!(!String::from_utf8_lossy(&response.body).contains("hello"));
    let opened = client.open_response(&prepared, response).unwrap();
    let decoded: Value = serde_json::from_slice(&opened.body).unwrap();
    assert_eq!(decoded["data"]["received"], payload);
    assert_eq!(decoded["data"]["pairToken"], Value::String(token.clone()));

    let unicode_prepared = client
        .prepare_request(
            "GET".to_string(),
            "/api/v1/chats/%E4%BD%A0%E5%A5%BD/echo".to_string(),
            None,
            vec![],
        )
        .unwrap();
    assert_eq!(unicode_prepared.path().unwrap(), "/api/v1/chats/你好/echo");
    let spec = unicode_prepared.request().unwrap();
    assert!(spec.url.contains("%E4%BD%A0%E5%A5%BD"));
    let response = http_client::send(&spec);
    let opened = client.open_response(&unicode_prepared, response).unwrap();
    let decoded: Value = serde_json::from_slice(&opened.body).unwrap();
    assert_eq!(decoded["data"]["name"], "你好");

    let turn_prepared = client
        .prepare_request(
            "GET".to_string(),
            "/api/v1/agents/chat/c1/turn-state".to_string(),
            None,
            vec![],
        )
        .unwrap();
    let response = http_client::send(&turn_prepared.request().unwrap());
    let opened = client.open_response(&turn_prepared, response).unwrap();
    let turn = parse_turn_state_response_str(&String::from_utf8(opened.body).unwrap()).unwrap();
    assert!(turn.running);
    assert!(!turn.awaiting_approval);

    let sse_prepared = client
        .prepare_request(
            "GET".to_string(),
            "/api/v1/agents/chat/c1/attach".to_string(),
            None,
            vec![],
        )
        .unwrap();
    let spec = sse_prepared.request().unwrap();
    let mut stream: TestHttpStream = http_client::open_stream(&spec);
    assert_eq!(stream.status, 200);
    assert!(header(&stream.headers, "content-type")
        .is_some_and(|value| value.starts_with("text/event-stream")));
    let decoder = client
        .open_event_stream(&sse_prepared, stream.status, stream.headers.clone())
        .unwrap();
    let mut plaintexts = Vec::new();
    let mut decoded_first_read: Option<usize> = None;
    let mut decoded_second_read: Option<usize> = None;
    let mut read_index = 0usize;
    let mut buffer = [0u8; 128];
    loop {
        let read = stream.read_some(&mut buffer).unwrap();
        if read == 0 {
            break;
        }
        let wire_chunk = String::from_utf8_lossy(&buffer[..read]).to_string();
        assert!(!wire_chunk.contains("hello"));
        assert!(!wire_chunk.contains("你好"));
        for event in decoder.push_chunk(buffer[..read].to_vec()).unwrap() {
            let text = String::from_utf8(event.plaintext).unwrap();
            if decoded_first_read.is_none() && text.contains("hello") {
                decoded_first_read = Some(read_index);
            }
            if decoded_second_read.is_none() && text.contains("你好") {
                decoded_second_read = Some(read_index);
            }
            plaintexts.push(text);
        }
        read_index += 1;
    }
    assert!(decoder.finish().unwrap().is_empty());
    assert_eq!(plaintexts.len(), 3);
    assert!(plaintexts[0].contains("hello"));
    assert!(plaintexts[1].contains("你好"));
    assert_eq!(plaintexts[2], ": ping\n\n");
    let first = decoded_first_read.expect("first event decoded");
    let second = decoded_second_read.expect("second event decoded");
    assert!(
        first < second,
        "first event must be delivered before the delayed second one"
    );
}
