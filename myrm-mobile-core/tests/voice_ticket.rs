//! Voice ticket request/response parser and real Python E2EE interop.

mod common;

use common::http_client;
use common::interop::{header, open_client, perform_handshake};
use common::python_server::PythonServer;
use myrm_mobile_core::protocol::constants::{
    E2EE_CONTENT_TYPE, E2EE_PAIR_HEADER, E2EE_SESSION_HEADER, VOICE_TICKET_PATH,
};
use myrm_mobile_core::{parse_voice_ticket_response, CoreError};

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
fn voice_ticket_request_roundtrips_over_real_e2ee_without_plaintext_token() {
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
    assert_eq!(header(&spec.headers, "Content-Type"), None);
    assert!(header(&spec.headers, E2EE_SESSION_HEADER).is_some());
    let pair_wire = header(&spec.headers, E2EE_PAIR_HEADER).expect("pair header");
    assert!(!pair_wire.contains(&token));
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    assert_eq!(
        header(&response.headers, "content-type"),
        Some(E2EE_CONTENT_TYPE)
    );
    let opened = client.open_response(&ticket_request, response).unwrap();
    let ticket = parse_voice_ticket_response(String::from_utf8(opened.body).unwrap()).unwrap();
    assert_eq!(ticket, "voice-ticket-test");
}
