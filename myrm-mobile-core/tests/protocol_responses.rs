//! Response opening: sealed JSON/SSE, plain acceptance, session-unknown classification and redirect guards.

use myrm_mobile_core::crypto::{
    b64url_encode, E2EESession, FrameContext, FrameKind, FrameSender, TransportKeys,
};
use myrm_mobile_core::protocol::{open_sealed_response, HttpHeader, HttpResponse, ResponseKind};
use myrm_mobile_core::CoreError;

fn new_session() -> E2EESession {
    E2EESession::new(
        "session-1".to_string(),
        Some([9u8; 32]),
        TransportKeys {
            initiator_to_responder: [1u8; 32],
            responder_to_initiator: [2u8; 32],
        },
    )
    .unwrap()
}

fn ctx(method: &str, path: &str) -> FrameContext {
    FrameContext {
        method: method.to_string(),
        path: path.to_string(),
    }
}

fn header(name: &str, value: &str) -> HttpHeader {
    HttpHeader {
        name: name.to_string(),
        value: value.to_string(),
    }
}

fn sealed_json(sender: &FrameSender, context: &FrameContext, plaintext: &[u8]) -> Vec<u8> {
    let frame = sender
        .seal(plaintext, &context.associated_data(FrameKind::Json))
        .unwrap();
    format!("{{\"v\":2,\"c\":\"{}\"}}", b64url_encode(&frame)).into_bytes()
}

fn sealed_event(sender: &FrameSender, context: &FrameContext, plaintext: &[u8]) -> Vec<u8> {
    let frame = sender
        .seal(plaintext, &context.associated_data(FrameKind::Event))
        .unwrap();
    format!(
        "event: e2ee_frame\ndata: {{\"v\":2,\"c\":\"{}\"}}\n\n",
        b64url_encode(&frame)
    )
    .into_bytes()
}

#[test]
fn sealed_json_opens_and_replaces_body_headers() {
    let session = new_session();
    let context = ctx("GET", "/api/v1/chats");
    let sender = FrameSender::new([2u8; 32]);
    let response = HttpResponse {
        status: 201,
        headers: vec![
            header("content-type", "application/e2ee+json"),
            header("content-length", "123"),
            header("cache-control", "no-store"),
            header("x-extra", "kept"),
        ],
        body: sealed_json(&sender, &context, b"{\"ok\":true}"),
    };
    let opened = open_sealed_response(&session, &context, "GET", &response).unwrap();
    assert_eq!(opened.kind, ResponseKind::Json);
    assert_eq!(opened.status, 201);
    assert_eq!(opened.body, b"{\"ok\":true}");
    assert!(opened.events.is_empty());
    assert!(!opened
        .headers
        .iter()
        .any(|item| item.name.eq_ignore_ascii_case("content-length")));
    let content_type = opened
        .headers
        .iter()
        .find(|item| item.name.eq_ignore_ascii_case("content-type"))
        .unwrap();
    assert_eq!(content_type.value, "application/json");
    assert_eq!(
        opened
            .headers
            .iter()
            .filter(|item| item.name.eq_ignore_ascii_case("content-type"))
            .count(),
        1
    );
    assert!(opened.headers.iter().any(|item| item.name == "x-extra"));
}

#[test]
fn tampered_replayed_or_misbound_responses_are_refused() {
    let context = ctx("GET", "/api/v1/chats");
    let sender = FrameSender::new([2u8; 32]);
    let mut body = sealed_json(&sender, &context, b"{\"ok\":true}");
    let last = body.len() - 2;
    body[last] = if body[last] == b'A' { b'B' } else { b'A' };
    let session = new_session();
    let tampered = HttpResponse {
        status: 200,
        headers: vec![header("content-type", "application/e2ee+json")],
        body,
    };
    assert!(open_sealed_response(&session, &context, "GET", &tampered).is_err());

    let sender = FrameSender::new([2u8; 32]);
    let session = new_session();
    let response = HttpResponse {
        status: 200,
        headers: vec![header("content-type", "application/e2ee+json")],
        body: sealed_json(&sender, &context, b"{}"),
    };
    assert!(open_sealed_response(&session, &context, "GET", &response).is_ok());
    assert!(open_sealed_response(&session, &context, "GET", &response).is_err());

    let sender = FrameSender::new([2u8; 32]);
    let session = new_session();
    let response = HttpResponse {
        status: 200,
        headers: vec![header("content-type", "application/e2ee+json")],
        body: sealed_json(&sender, &context, b"{}"),
    };
    let other = ctx("GET", "/api/v1/chats/other");
    assert!(open_sealed_response(&session, &other, "GET", &response).is_err());
}

#[test]
fn plain_response_rules_match_the_browser() {
    let session = new_session();
    let context = ctx("GET", "/api/v1/x");
    for (status, body) in [
        (401u16, b"{\"detail\":\"no\"}".to_vec()),
        (409, b"{\"detail\":\"conflict\"}".to_vec()),
        (500, vec![]),
    ] {
        let response = HttpResponse {
            status,
            headers: vec![header("content-type", "application/json")],
            body: body.clone(),
        };
        let opened = open_sealed_response(&session, &context, "GET", &response).unwrap();
        assert_eq!(opened.kind, ResponseKind::Plain);
        assert_eq!(opened.body, body);
    }
    for status in [204u16, 205, 304] {
        let response = HttpResponse {
            status,
            headers: vec![],
            body: b"ignored".to_vec(),
        };
        let opened = open_sealed_response(&session, &context, "DELETE", &response).unwrap();
        assert_eq!(opened.kind, ResponseKind::Plain);
    }
    let empty_ok = HttpResponse {
        status: 200,
        headers: vec![],
        body: Vec::new(),
    };
    assert_eq!(
        open_sealed_response(&session, &context, "GET", &empty_ok)
            .unwrap()
            .kind,
        ResponseKind::Plain
    );

    for content_type in ["application/json", "text/html", "text/plain"] {
        let unsealed = HttpResponse {
            status: 200,
            headers: vec![header("content-type", content_type)],
            body: b"{\"leaked\":true}".to_vec(),
        };
        assert!(matches!(
            open_sealed_response(&session, &context, "GET", &unsealed),
            Err(CoreError::UnsealedResponse)
        ));
    }
    let failing_stream = HttpResponse {
        status: 500,
        headers: vec![header("content-type", "text/event-stream")],
        body: b"{\"detail\":\"boom\"}".to_vec(),
    };
    assert_eq!(
        open_sealed_response(&session, &context, "GET", &failing_stream)
            .unwrap()
            .kind,
        ResponseKind::Plain
    );
    let empty_stream = HttpResponse {
        status: 200,
        headers: vec![header("content-type", "text/event-stream")],
        body: Vec::new(),
    };
    assert_eq!(
        open_sealed_response(&session, &context, "GET", &empty_stream)
            .unwrap()
            .kind,
        ResponseKind::Plain
    );
}

#[test]
fn complete_event_stream_is_decoded_and_plain_events_fail_closed() {
    let session = new_session();
    let context = ctx("GET", "/api/v1/agents/chat/c1/attach");
    let sender = FrameSender::new([2u8; 32]);
    let mut body = Vec::new();
    body.extend_from_slice(b": keepalive\n\n");
    body.extend_from_slice(&sealed_event(&sender, &context, b"data: {\"a\":1}\n\n"));
    body.extend_from_slice(&sealed_event(&sender, &context, b": ping\n\n"));
    let response = HttpResponse {
        status: 200,
        headers: vec![
            header("content-type", "text/event-stream; charset=utf-8"),
            header("content-length", "999"),
        ],
        body: body.clone(),
    };
    let opened = open_sealed_response(&session, &context, "GET", &response).unwrap();
    assert_eq!(opened.kind, ResponseKind::EventStream);
    let events: Vec<Vec<u8>> = opened
        .events
        .iter()
        .map(|event| event.plaintext.clone())
        .collect();
    assert_eq!(
        events,
        vec![b"data: {\"a\":1}\n\n".to_vec(), b": ping\n\n".to_vec()]
    );
    assert!(!opened
        .headers
        .iter()
        .any(|item| item.name.eq_ignore_ascii_case("content-length")));

    let session = new_session();
    let sender = FrameSender::new([2u8; 32]);
    let plain_event = HttpResponse {
        status: 200,
        headers: vec![header("content-type", "text/event-stream")],
        body: b"data: {\"injected\":true}\n\n".to_vec(),
    };
    assert!(open_sealed_response(&session, &context, "GET", &plain_event).is_err());

    let mut mixed = sealed_event(&sender, &context, b"data: ok\n\n");
    mixed.extend_from_slice(b"event: other\ndata: {}\n\n");
    let mixed_response = HttpResponse {
        status: 200,
        headers: vec![header("content-type", "text/event-stream")],
        body: mixed,
    };
    assert!(matches!(
        open_sealed_response(&session, &context, "GET", &mixed_response),
        Err(CoreError::UnsealedEvent { .. })
    ));
}

#[test]
fn session_unknown_and_upgrade_are_classified_precisely() {
    let session = new_session();
    let context = ctx("POST", "/api/v1/echo");
    let unknown = HttpResponse {
        status: 409,
        headers: vec![header("content-type", "application/json")],
        body: b"{\"detail\":\"E2EE session expired\",\"code\":\"e2ee_session_unknown\"}".to_vec(),
    };
    assert_eq!(
        open_sealed_response(&session, &context, "POST", &unknown)
            .unwrap()
            .kind,
        ResponseKind::SessionUnknown
    );

    let ordinary = HttpResponse {
        status: 409,
        headers: vec![header("content-type", "application/json")],
        body: b"{\"detail\":\"version conflict\"}".to_vec(),
    };
    assert_eq!(
        open_sealed_response(&session, &context, "POST", &ordinary)
            .unwrap()
            .kind,
        ResponseKind::Plain
    );

    let sender = FrameSender::new([2u8; 32]);
    let sealed_conflict = HttpResponse {
        status: 409,
        headers: vec![header("content-type", "application/e2ee+json")],
        body: sealed_json(&sender, &context, b"{\"detail\":\"version conflict\"}"),
    };
    let opened = open_sealed_response(&session, &context, "POST", &sealed_conflict).unwrap();
    assert_eq!(opened.kind, ResponseKind::Json);
    assert_eq!(opened.status, 409);

    let upgrade_header = HttpResponse {
        status: 426,
        headers: vec![
            header("upgrade", "myrm-e2ee/2"),
            header("content-type", "application/json"),
        ],
        body: b"{\"detail\":{}}".to_vec(),
    };
    assert_eq!(
        open_sealed_response(&session, &context, "POST", &upgrade_header)
            .unwrap()
            .kind,
        ResponseKind::UpgradeRequired
    );
    let upgrade_body = HttpResponse {
        status: 426,
        headers: vec![header("content-type", "application/json")],
        body: b"{\"detail\":{\"code\":\"e2ee_upgrade_required\"}}".to_vec(),
    };
    assert_eq!(
        open_sealed_response(&session, &context, "POST", &upgrade_body)
            .unwrap()
            .kind,
        ResponseKind::UpgradeRequired
    );
}

#[test]
fn encrypted_write_redirects_are_forbidden_while_read_redirects_surface() {
    let session = new_session();
    for method in ["POST", "PUT", "PATCH", "DELETE"] {
        let context = ctx(method, "/api/v1/x");
        for status in [301u16, 302, 303, 307, 308] {
            let response = HttpResponse {
                status,
                headers: vec![header("location", "/elsewhere")],
                body: Vec::new(),
            };
            assert!(
                matches!(
                    open_sealed_response(&session, &context, method, &response),
                    Err(CoreError::RedirectForbidden { status: seen }) if seen == status
                ),
                "{method} {status} must be refused"
            );
        }
        let not_modified = HttpResponse {
            status: 304,
            headers: vec![header("location", "/elsewhere")],
            body: Vec::new(),
        };
        assert_eq!(
            open_sealed_response(&session, &context, method, &not_modified)
                .unwrap()
                .kind,
            ResponseKind::Plain
        );
    }
    let context = ctx("GET", "/api/v1/x");
    let redirect = HttpResponse {
        status: 302,
        headers: vec![header("location", "/elsewhere")],
        body: Vec::new(),
    };
    let opened = open_sealed_response(&session, &context, "GET", &redirect).unwrap();
    assert_eq!(opened.kind, ResponseKind::Plain);
    assert_eq!(opened.status, 302);
}
