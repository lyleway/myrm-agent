//! Session recovery and write-retry boundaries against the real Python E2EE server.

mod common;

use common::http_client;
use common::interop::{header, open_client, perform_handshake};
use common::python_server::PythonServer;
use myrm_mobile_core::protocol::constants::E2EE_SESSION_HEADER;
use myrm_mobile_core::protocol::ResponseKind;
use myrm_mobile_core::{retry_decision, CoreError, RetryFailureKind};

#[test]
fn forgetting_sessions_triggers_single_rehandshake_recovery_and_retry_is_bounded() {
    let server = PythonServer::start();
    let (client, _) = open_client(&server);
    perform_handshake(&client);

    let first = client
        .prepare_request(
            "GET".to_string(),
            "/api/v1/remote-access/mobile/sessions".to_string(),
            None,
            vec![],
        )
        .unwrap();
    let first_spec = first.request().unwrap();
    let old_session_header = header(&first_spec.headers, E2EE_SESSION_HEADER)
        .unwrap()
        .to_string();
    let ok_response = http_client::send(&first_spec);
    assert_eq!(
        client.open_response(&first, ok_response).unwrap().status,
        200
    );

    assert_eq!(
        http_client::send_raw("POST", &server.url("/__test/forget_sessions"), None).status,
        200
    );
    let stale = client
        .prepare_request(
            "GET".to_string(),
            "/api/v1/remote-access/mobile/sessions".to_string(),
            None,
            vec![],
        )
        .unwrap();
    let response = http_client::send(&stale.request().unwrap());
    assert_eq!(response.status, 409);
    let opened = client.open_response(&stale, response).unwrap();
    assert_eq!(opened.kind, ResponseKind::SessionUnknown);
    assert!(matches!(
        client.prepare_retry(&stale),
        Err(CoreError::RetryNotAllowed { .. })
    ));

    let renewed = perform_handshake(&client);
    assert_eq!(renewed.generation, 2);
    let retry = client.prepare_retry(&stale).unwrap();
    assert!(retry.is_session_recovery_attempt().unwrap());
    let retry_spec = retry.request().unwrap();
    assert_ne!(
        header(&retry_spec.headers, E2EE_SESSION_HEADER).unwrap(),
        old_session_header
    );
    assert_ne!(
        header(&retry_spec.headers, E2EE_SESSION_HEADER),
        header(&stale.request().unwrap().headers, E2EE_SESSION_HEADER)
    );

    assert_eq!(
        http_client::send_raw("POST", &server.url("/__test/forget_sessions"), None).status,
        200
    );
    let response = http_client::send(&retry_spec);
    assert_eq!(response.status, 409);
    assert_eq!(
        client.open_response(&retry, response).unwrap().kind,
        ResponseKind::SessionUnknown
    );
    perform_handshake(&client);
    assert!(matches!(
        client.prepare_retry(&retry),
        Err(CoreError::RetryAlreadyUsed)
    ));
    assert!(matches!(
        client.prepare_retry(&stale),
        Err(CoreError::RetryAlreadyUsed)
    ));

    let fresh = client
        .prepare_request(
            "GET".to_string(),
            "/api/v1/remote-access/mobile/sessions".to_string(),
            None,
            vec![],
        )
        .unwrap();
    let response = http_client::send(&fresh.request().unwrap());
    let opened = client.open_response(&fresh, response).unwrap();
    assert_eq!(opened.kind, ResponseKind::Json);
    assert_eq!(opened.status, 200);
}

#[test]
fn unauthenticated_session_unknown_never_auto_replays_a_write() {
    let server = PythonServer::start();
    let (client, _) = open_client(&server);
    perform_handshake(&client);

    let write = client
        .prepare_request(
            "POST".to_string(),
            "/api/v1/echo".to_string(),
            Some(b"{\"approval\":\"approve\"}".to_vec()),
            vec![],
        )
        .unwrap();
    assert_eq!(
        http_client::send_raw("POST", &server.url("/__test/forget_sessions"), None).status,
        200
    );
    let response = http_client::send(&write.request().unwrap());
    assert_eq!(response.status, 409);
    let opened = client.open_response(&write, response).unwrap();
    assert_eq!(opened.kind, ResponseKind::SessionUnknown);
    assert!(matches!(
        client.prepare_retry(&write),
        Err(CoreError::RetryNotAllowed { .. })
    ));
    let renewed = perform_handshake(&client);
    assert_eq!(renewed.generation, 2);
    assert!(
        matches!(
            client.prepare_retry(&write),
            Err(CoreError::RetryNotAllowed { .. })
        ),
        "a write must not be auto-replayed even after re-handshaking"
    );
    let decision = retry_decision("POST".to_string(), RetryFailureKind::SessionUnknown);
    assert!(!decision.allowed);
    assert!(decision.requires_rehandshake);
    assert_eq!(decision.max_attempts, 0);
    // An explicit fresh request after host-side state verification remains possible.
    let fresh = client
        .prepare_request(
            "POST".to_string(),
            "/api/v1/echo".to_string(),
            Some(b"{\"approval\":\"approve\"}".to_vec()),
            vec![],
        )
        .unwrap();
    let response = http_client::send(&fresh.request().unwrap());
    assert_eq!(client.open_response(&fresh, response).unwrap().status, 200);
}

#[test]
fn ordinary_conflict_and_redirect_never_trigger_write_replay() {
    let server = PythonServer::start();
    let (client, _token) = open_client(&server);
    perform_handshake(&client);

    let conflict = client
        .prepare_request(
            "POST".to_string(),
            "/api/v1/conflict".to_string(),
            Some(b"{\"approval\":true}".to_vec()),
            vec![],
        )
        .unwrap();
    let response = http_client::send(&conflict.request().unwrap());
    assert_eq!(response.status, 409);
    let opened = client.open_response(&conflict, response).unwrap();
    assert_eq!(opened.kind, ResponseKind::Json);
    assert_eq!(opened.status, 409);
    assert!(matches!(
        client.prepare_retry(&conflict),
        Err(CoreError::RetryNotAllowed { .. })
    ));

    let redirect = client
        .prepare_request(
            "POST".to_string(),
            "/api/v1/redirect-post".to_string(),
            None,
            vec![],
        )
        .unwrap();
    let response = http_client::send(&redirect.request().unwrap());
    assert_eq!(response.status, 307);
    assert!(matches!(
        client.open_response(&redirect, response),
        Err(CoreError::RedirectForbidden { status: 307 })
    ));
    assert!(matches!(
        client.prepare_retry(&redirect),
        Err(CoreError::RetryNotAllowed { .. })
    ));

    for method in ["POST", "PUT", "PATCH"] {
        for failure in [
            RetryFailureKind::Timeout,
            RetryFailureKind::Disconnected,
            RetryFailureKind::OrdinaryConflict,
        ] {
            let decision = retry_decision(method.to_string(), failure);
            assert!(!decision.allowed);
        }
    }
}
