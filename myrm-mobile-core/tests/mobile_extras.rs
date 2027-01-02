//! Voice ticket request/response and sealed attachment upload helper (including real Python E2EE interop).

mod common;

use common::http_client;
use common::interop::{header, open_client, perform_handshake};
use common::python_server::PythonServer;
use myrm_mobile_core::protocol::constants::{
    ATTACHMENT_UPLOAD_PATH, E2EE_CONTENT_TYPE, E2EE_PAIR_HEADER, E2EE_SESSION_HEADER,
    VOICE_TICKET_PATH,
};
use myrm_mobile_core::{
    attachment_max_bytes, parse_voice_ticket_response, CoreError, MAX_ATTACHMENT_BYTES,
};
use serde_json::Value;

#[test]
fn voice_ticket_response_parser_is_strict() {
    assert_eq!(
        parse_voice_ticket_response(
            r#"{"success":true,"data":{"ticket":"  voice-ticket-1  "}}"#.to_string()
        )
        .unwrap(),
        "voice-ticket-1"
    );
    assert_eq!(
        parse_voice_ticket_response(r#"{"data":{"ticket":"ticket-2"}}"#.to_string()).unwrap(),
        "ticket-2"
    );
    for bad in [
        "not-json",
        "[]",
        r#"{"success":true}"#,
        r#"{"success":true,"data":{}}"#,
        r#"{"success":true,"data":{"ticket":""}}"#,
        r#"{"success":true,"data":{"ticket":5}}"#,
        r#"{"success":false,"data":{"ticket":"should-not-pass"}}"#,
    ] {
        assert!(
            matches!(
                parse_voice_ticket_response(bad.to_string()),
                Err(CoreError::InvalidResponse { .. }) | Err(CoreError::InvalidJson { .. })
            ),
            "voice ticket response {bad:?} must fail"
        );
    }
}

#[test]
fn voice_ticket_request_and_attachment_upload_roundtrip_over_real_e2ee() {
    assert_eq!(attachment_max_bytes(), MAX_ATTACHMENT_BYTES);
    assert_eq!(MAX_ATTACHMENT_BYTES, 50 * 1024 * 1024);

    let server = PythonServer::start();
    let (client, token) = open_client(&server);
    perform_handshake(&client);

    let ticket_request = client.prepare_voice_ticket_request().unwrap();
    assert_eq!(ticket_request.method().unwrap(), "POST");
    assert_eq!(ticket_request.path().unwrap(), VOICE_TICKET_PATH);
    assert!(!ticket_request.is_safe_read().unwrap());
    let spec = ticket_request.request().unwrap();
    assert_eq!(spec.method, "POST");
    assert_eq!(spec.url, server.url(VOICE_TICKET_PATH));
    assert_eq!(spec.body, None);
    assert!(!spec.follow_redirects);
    assert!(header(&spec.headers, E2EE_SESSION_HEADER).is_some());
    let pair_wire = header(&spec.headers, E2EE_PAIR_HEADER).expect("pair header");
    assert!(!pair_wire.contains(&token));
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    let opened = client.open_response(&ticket_request, response).unwrap();
    let ticket = parse_voice_ticket_response(String::from_utf8(opened.body).unwrap()).unwrap();
    assert_eq!(ticket, "voice-ticket-test");

    let content = b"attachment body \xE4\xBD\xA0\xE5\xA5\xBD".to_vec();
    let upload = client
        .prepare_attachment_upload_request(
            "notes.txt".into(),
            "text/plain".into(),
            content.clone(),
            Some("chat-live".into()),
        )
        .unwrap();
    assert_eq!(upload.method().unwrap(), "POST");
    assert_eq!(upload.path().unwrap(), ATTACHMENT_UPLOAD_PATH);
    let spec = upload.request().unwrap();
    assert_eq!(spec.url, server.url(ATTACHMENT_UPLOAD_PATH));
    assert_eq!(
        header(&spec.headers, "Content-Type"),
        Some(E2EE_CONTENT_TYPE)
    );
    let wire_body = spec.body.clone().unwrap();
    assert!(!String::from_utf8_lossy(&wire_body).contains("attachment body"));
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    let opened = client.open_response(&upload, response).unwrap();
    let decoded: Value = serde_json::from_slice(&opened.body).unwrap();
    let data = &decoded["data"];
    assert_eq!(data["seen_filename"], "notes.txt");
    assert_eq!(data["seen_part_content_type"], "text/plain");
    assert_eq!(data["seen_chat_id"], "chat-live");
    assert_eq!(data["seen_multipart"], true);
    assert_eq!(data["seen_content"], String::from_utf8(content).unwrap());

    let bad_name = client.prepare_attachment_upload_request(
        "  ".into(),
        "text/plain".into(),
        b"x".to_vec(),
        None,
    );
    assert!(matches!(bad_name, Err(CoreError::InvalidRequest { .. })));
    let bad_type = client.prepare_attachment_upload_request(
        "a.txt".into(),
        "text/plain\r\nX-Evil: 1".into(),
        b"x".to_vec(),
        None,
    );
    assert!(matches!(bad_type, Err(CoreError::InvalidRequest { .. })));
    let oversized = vec![0u8; MAX_ATTACHMENT_BYTES as usize + 1];
    let rejected = client.prepare_attachment_upload_request(
        "big.bin".into(),
        "application/octet-stream".into(),
        oversized,
        None,
    );
    assert!(matches!(rejected, Err(CoreError::InvalidRequest { .. })));
}
