//! Sealed request construction: context binding, body/pair frames, headers and URL rules.

use myrm_mobile_core::crypto::{
    b64url_decode, parse_envelope, E2EESession, FrameContext, FrameKind, FrameReceiver,
    TransportKeys,
};
use myrm_mobile_core::protocol::{
    build_sealed_request, HttpHeader, SealedRequestInput, SealedRequestPlan, TargetOrigin,
};
use myrm_mobile_core::CoreError;
use url::Url;

fn session() -> E2EESession {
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

struct Input<'a> {
    pair_token: Option<&'a str>,
    method: &'a str,
    target: &'a str,
    body: Option<Vec<u8>>,
    headers: Vec<HttpHeader>,
    cookie: Option<&'a str>,
}

impl<'a> Input<'a> {
    fn new(method: &'a str, target: &'a str) -> Self {
        Self {
            pair_token: None,
            method,
            target,
            body: None,
            headers: Vec::new(),
            cookie: None,
        }
    }
}

fn seal(session: &E2EESession, input: Input<'_>) -> Result<SealedRequestPlan, CoreError> {
    let origin = Url::parse("http://desktop.test").unwrap();
    build_sealed_request(
        TargetOrigin {
            url: &origin,
            text: "http://desktop.test",
        },
        SealedRequestInput {
            session,
            pair_token: input.pair_token,
            method: input.method,
            target: input.target,
            body: input.body,
            extra_headers: &input.headers,
            cookie_header: input.cookie,
        },
    )
}

fn header<'a>(headers: &'a [HttpHeader], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|item| item.name.eq_ignore_ascii_case(name))
        .map(|item| item.value.as_str())
}

fn open_frame(
    receiver: &FrameReceiver,
    wire: &str,
    kind: FrameKind,
    context: &FrameContext,
) -> Vec<u8> {
    receiver
        .open(
            &b64url_decode(wire).unwrap(),
            &context.associated_data(kind),
        )
        .unwrap()
}

#[test]
fn get_with_pair_token_binds_decoded_path_without_query() {
    let session = session();
    let plan = seal(
        &session,
        Input {
            pair_token: Some("pair-token-value"),
            headers: vec![HttpHeader {
                name: "Accept".into(),
                value: "application/json".into(),
            }],
            cookie: Some("myrm_device=abcdefghijklmnopqrstuv"),
            ..Input::new(
                "get",
                "/api/v1/chats/%E4%BD%A0%E5%A5%BD/messages?limit=5&q=a%20b",
            )
        },
    )
    .unwrap();
    assert_eq!(plan.method, "GET");
    assert_eq!(plan.context.method, "GET");
    assert_eq!(plan.context.path, "/api/v1/chats/你好/messages");
    assert_eq!(
        plan.request.url,
        "http://desktop.test/api/v1/chats/%E4%BD%A0%E5%A5%BD/messages?limit=5&q=a%20b"
    );
    assert!(!plan.request.follow_redirects);
    assert_eq!(plan.request.body, None);
    assert_eq!(
        header(&plan.request.headers, "X-E2EE-Session"),
        Some("session-1")
    );
    assert_eq!(
        header(&plan.request.headers, "Accept"),
        Some("application/json")
    );
    assert_eq!(
        header(&plan.request.headers, "Cookie"),
        Some("myrm_device=abcdefghijklmnopqrstuv")
    );
    let pair_wire = header(&plan.request.headers, "X-E2EE-Pair-Token").expect("pair header");
    assert!(!pair_wire.contains("pair-token-value"));
    let receiver = FrameReceiver::with_default_window([1u8; 32]).unwrap();
    assert_eq!(
        open_frame(&receiver, pair_wire, FrameKind::Pair, &plan.context),
        b"pair-token-value"
    );
}

#[test]
fn post_body_is_sealed_and_preserves_plaintext_for_retry() {
    let session = session();
    let plaintext = b"{\"message\":\"hello\"}";
    let plan = seal(
        &session,
        Input {
            pair_token: Some("pair-1"),
            body: Some(plaintext.to_vec()),
            headers: vec![HttpHeader {
                name: "Content-Type".into(),
                value: "application/json".into(),
            }],
            ..Input::new("post", "/api/v1/agents/agent-stream")
        },
    )
    .unwrap();
    assert_eq!(plan.method, "POST");
    assert_eq!(plan.plaintext_body.as_deref(), Some(plaintext.as_slice()));
    let body = plan.request.body.as_ref().unwrap();
    assert!(!body
        .windows(plaintext.len())
        .any(|window| window == plaintext));
    assert_eq!(
        header(&plan.request.headers, "Content-Type"),
        Some("application/e2ee+json")
    );
    assert_eq!(
        plan.request
            .headers
            .iter()
            .filter(|item| item.name.eq_ignore_ascii_case("content-type"))
            .count(),
        1
    );
    let envelope = String::from_utf8(body.clone()).unwrap();
    let frame = parse_envelope(&envelope).unwrap();
    let receiver = FrameReceiver::with_default_window([1u8; 32]).unwrap();
    assert_eq!(
        open_frame(&receiver, &frame, FrameKind::Body, &plan.context),
        plaintext
    );
    let pair_wire = header(&plan.request.headers, "X-E2EE-Pair-Token").unwrap();
    assert_eq!(
        open_frame(&receiver, pair_wire, FrameKind::Pair, &plan.context),
        b"pair-1"
    );
}

#[test]
fn empty_body_post_is_not_retyped_and_body_methods_are_enforced() {
    let session = session();
    let plan = seal(
        &session,
        Input {
            body: Some(Vec::new()),
            headers: vec![HttpHeader {
                name: "Content-Type".into(),
                value: "application/json".into(),
            }],
            ..Input::new("POST", "/api/v1/empty")
        },
    )
    .unwrap();
    assert_eq!(plan.request.body, Some(Vec::new()));
    assert_eq!(
        header(&plan.request.headers, "Content-Type"),
        Some("application/json")
    );
    assert_eq!(header(&plan.request.headers, "X-E2EE-Pair-Token"), None);
    for method in ["GET", "HEAD", "DELETE", "OPTIONS"] {
        for body in [None, Some(Vec::new()), Some(b"x".to_vec())] {
            let result = seal(
                &session,
                Input {
                    body: body.clone(),
                    ..Input::new(method, "/api/v1/x")
                },
            );
            if body.is_some() {
                assert!(
                    result.is_err(),
                    "{method} with body {body:?} must be refused"
                );
            } else {
                assert!(result.is_ok());
            }
        }
    }
    for method in ["PUT", "PATCH"] {
        let result = seal(
            &session,
            Input {
                body: Some(b"{}".to_vec()),
                ..Input::new(method, "/api/v1/x")
            },
        );
        assert!(result.is_ok());
    }
}

#[test]
fn unsafe_headers_targets_and_methods_are_refused() {
    let session = session();
    let with = |target: &str, headers: Vec<HttpHeader>, method: &str| {
        seal(
            &session,
            Input {
                headers,
                ..Input::new(method, target)
            },
        )
    };
    for target in [
        "api/v1/x",
        "//evil.example/x",
        "/\\evil.example/x",
        "/api/v1/x#fragment",
        "/api/v1/x\r\nInjected: 1",
        "/api/v1/%",
        "/api/v1/%FF",
    ] {
        assert!(
            with(target, vec![], "GET").is_err(),
            "target {target:?} must be refused"
        );
    }
    for name in [
        "Host",
        "Cookie",
        "Content-Length",
        "Connection",
        "Transfer-Encoding",
        "Upgrade",
        "X-E2EE-Session",
        "X-E2EE-Pair-Token",
        "Proxy-Authorization",
        "proxy-custom",
        "Bad Name",
    ] {
        let header = HttpHeader {
            name: name.to_string(),
            value: "v".to_string(),
        };
        assert!(
            with("/api/v1/x", vec![header], "GET").is_err(),
            "header {name} must be refused"
        );
    }
    for value in ["a\r\nInjected: 1", "a\0b", "a\u{7f}b"] {
        let header = HttpHeader {
            name: "X-Note".to_string(),
            value: value.to_string(),
        };
        assert!(with("/api/v1/x", vec![header], "GET").is_err());
    }
    for method in ["", "GE T", "GET\n"] {
        assert!(with("/api/v1/x", vec![], method).is_err());
    }
    let header = HttpHeader {
        name: "Accept".into(),
        value: "text/event-stream".into(),
    };
    assert!(with("/api/v1/x", vec![header], "GET").is_ok());
}

#[test]
fn query_and_unicode_path_reach_wire_but_only_decoded_path_is_authenticated() {
    let session = session();
    let plan = seal(
        &session,
        Input::new("GET", "/api/v1/chats/你好/messages?view=live"),
    )
    .unwrap();
    assert_eq!(
        plan.request.url,
        "http://desktop.test/api/v1/chats/%E4%BD%A0%E5%A5%BD/messages?view=live"
    );
    assert_eq!(plan.context.path, "/api/v1/chats/你好/messages");
    let plan = seal(
        &session,
        Input::new("GET", "/api/v1/chats/%E4%BD%A0%E5%A5%BD/messages?view=live"),
    )
    .unwrap();
    assert_eq!(plan.context.path, "/api/v1/chats/你好/messages");
}
