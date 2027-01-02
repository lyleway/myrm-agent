//! Native push device registration requests and closed outer payload parser (including real Python E2EE interop).

mod common;

use common::http_client;
use common::interop::{header, open_client, perform_handshake};
use common::python_server::PythonServer;
use myrm_mobile_core::protocol::constants::{
    E2EE_CONTENT_TYPE, E2EE_PAIR_HEADER, E2EE_SESSION_HEADER, MOBILE_PUSH_REGISTER_PATH,
    MOBILE_PUSH_UNREGISTER_PATH,
};
use myrm_mobile_core::{
    parse_mobile_push_payload, CoreError, MobilePushPayloadDto, MobilePushType,
};
use serde_json::Value;

#[test]
fn outer_push_payload_parser_enforces_closed_types_and_fields() {
    let approved = parse_mobile_push_payload(
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"Q2lwaGVydGV4dC1mcmFtZQ"}"#
            .to_string(),
    )
    .unwrap();
    assert_eq!(
        approved,
        MobilePushPayloadDto {
            push_type: MobilePushType::ApprovalRequest,
            chat_id: Some("chat-1".into()),
            envelope: "Q2lwaGVydGV4dC1mcmFtZQ".into(),
        }
    );
    for (wire, expected_type) in [
        ("approval_request", MobilePushType::ApprovalRequest),
        ("turn_complete", MobilePushType::TurnComplete),
        ("turn_failed", MobilePushType::TurnFailed),
        ("message", MobilePushType::Message),
        ("background_task", MobilePushType::BackgroundTask),
        ("system", MobilePushType::System),
    ] {
        let dto = parse_mobile_push_payload(format!(
            r#"{{"type":"{wire}","chatId":null,"envelope":"c2VhbGVk"}}"#
        ))
        .unwrap();
        assert_eq!(dto.push_type, expected_type);
        assert_eq!(dto.chat_id, None);
        assert_eq!(dto.envelope, "c2VhbGVk");
    }
    let max_envelope = "A".repeat(16384);
    let dto = parse_mobile_push_payload(format!(
        r#"{{"type":"message","chatId":"chat:9","envelope":"{max_envelope}"}}"#
    ))
    .unwrap();
    assert_eq!(dto.chat_id.as_deref(), Some("chat:9"));
    assert_eq!(dto.envelope.len(), 16384);
}

#[test]
fn outer_push_payload_parser_rejects_plaintext_or_malformed_outer_data() {
    let valid_envelope = "c2VhbGVk";
    let with_extra = [
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"c2VhbGVk","title":"Secret"}"#,
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"c2VhbGVk","body":"Secret"}"#,
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"c2VhbGVk","prompt":"Secret"}"#,
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"c2VhbGVk","reason":"Secret"}"#,
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"c2VhbGVk","preview":"Secret"}"#,
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"c2VhbGVk","token":"secret-token"}"#,
        r#"{"type":"approval_request","chatId":"chat-1","envelope":"c2VhbGVk","aps":{"alert":"Secret"}}"#,
    ];
    for payload in with_extra {
        let error = parse_mobile_push_payload(payload.to_string()).unwrap_err();
        assert!(
            matches!(error, CoreError::InvalidResponse { .. }),
            "extra outer field must be refused: {payload}"
        );
        let text = error.to_string();
        assert!(!text.contains("Secret") && !text.contains("secret-token"));
    }
    let malformed = [
        "not-json".to_string(),
        "[]".to_string(),
        format!(r#"{{"type":"approval_request","envelope":"{valid_envelope}"}}"#),
        format!(r#"{{"chatId":"chat-1","envelope":"{valid_envelope}"}}"#),
        r#"{"type":"approval_request","chatId":"chat-1"}"#.to_string(),
        r#"{"type":"approval_request","chatId":"chat-1","envelope":5}"#.to_string(),
        r#"{"type":"APPROVAL_REQUEST","chatId":"chat-1","envelope":"c2VhbGVk"}"#.to_string(),
        r#"{"type":" approval_request ","chatId":"chat-1","envelope":"c2VhbGVk"}"#.to_string(),
        r#"{"type":"turn_complete_with_prose","chatId":"chat-1","envelope":"c2VhbGVk"}"#
            .to_string(),
        r#"{"type":"message","chatId":"","envelope":"c2VhbGVk"}"#.to_string(),
        r#"{"type":"message","chatId":"chat with spaces","envelope":"c2VhbGVk"}"#.to_string(),
        r#"{"type":"message","chatId":"../chat","envelope":"c2VhbGVk"}"#.to_string(),
        format!(
            r#"{{"type":"message","chatId":"{}","envelope":"c2VhbGVk"}}"#,
            "c".repeat(129)
        ),
        r#"{"type":"message","chatId":5,"envelope":"c2VhbGVk"}"#.to_string(),
        r#"{"type":"message","chatId":"chat-1","envelope":""}"#.to_string(),
        r#"{"type":"message","chatId":"chat-1","envelope":"plaintext with spaces"}"#.to_string(),
        r#"{"type":"message","chatId":"chat-1","envelope":"line\nbreak"}"#.to_string(),
        format!(
            r#"{{"type":"message","chatId":"chat-1","envelope":"{}"}}"#,
            "A".repeat(16385)
        ),
    ];
    for payload in malformed {
        assert!(
            matches!(
                parse_mobile_push_payload(payload.clone()),
                Err(CoreError::InvalidResponse { .. }) | Err(CoreError::InvalidJson { .. })
            ),
            "malformed outer payload must be refused: {payload}"
        );
    }
}

#[test]
fn push_requests_reject_invalid_inputs_before_sealing() {
    let store = common::MemoryCredentialStore::new();
    let profile = myrm_mobile_core::HostProfile {
        profile_id: "push-validation".into(),
        base_url: "http://192.168.1.2:8080".into(),
        channel: myrm_mobile_core::MobileChannel::Lan,
        relay_device_id: None,
        registered_projects: vec![],
    };
    let client = myrm_mobile_core::MobileClient::new(profile, Box::new(store)).unwrap();
    for (device, transport, token, host) in [
        ("", "apns", "token-1", None),
        ("bad device", "apns", "token-1", None),
        ("device-a", "web_push", "token-1", None),
        ("device-a", "apns", "", None),
        ("device-a", "apns", "bad token", None),
        ("device-a", "apns", "token-1", Some("bad host".into())),
    ] {
        assert!(matches!(
            client.prepare_push_register_request(
                device.into(),
                transport.into(),
                token.into(),
                host,
            ),
            Err(CoreError::InvalidRequest { .. })
        ));
    }
    for (device, transport, host) in [
        ("", None, None),
        ("bad device", None, None),
        ("device-a", Some("web_push".into()), None),
        ("device-a", None, Some("".into())),
    ] {
        assert!(matches!(
            client.prepare_push_unregister_request(device.into(), transport, host),
            Err(CoreError::InvalidRequest { .. })
        ));
    }
}

#[test]
fn push_register_and_unregister_roundtrip_over_real_e2ee() {
    let server = PythonServer::start();
    let (client, token) = open_client(&server);
    perform_handshake(&client);

    let register = client
        .prepare_push_register_request(
            "device-a".into(),
            " APNS ".into(),
            "a1b2c3d4".into(),
            Some("host_1".into()),
        )
        .unwrap();
    assert_eq!(register.method().unwrap(), "POST");
    assert_eq!(register.path().unwrap(), MOBILE_PUSH_REGISTER_PATH);
    assert!(!register.is_safe_read().unwrap());
    let spec = register.request().unwrap();
    assert_eq!(spec.url, server.url(MOBILE_PUSH_REGISTER_PATH));
    assert_eq!(
        header(&spec.headers, "Content-Type"),
        Some(E2EE_CONTENT_TYPE)
    );
    assert!(header(&spec.headers, E2EE_SESSION_HEADER).is_some());
    let pair_wire = header(&spec.headers, E2EE_PAIR_HEADER).expect("pair header");
    assert!(!pair_wire.contains(&token));
    let wire = String::from_utf8_lossy(spec.body.as_ref().unwrap());
    assert!(!wire.contains("device-a") && !wire.contains("a1b2c3d4"));
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    let opened = client.open_response(&register, response).unwrap();
    let decoded: Value = serde_json::from_slice(&opened.body).unwrap();
    assert_eq!(decoded["data"]["deviceId"], "device-a");
    assert_eq!(decoded["data"]["transport"], "apns");
    assert_eq!(decoded["data"]["registered"], true);
    assert_eq!(decoded["data"]["seenHostId"], "host_1");
    assert!(!String::from_utf8_lossy(&opened.body).contains("a1b2c3d4"));

    let unregister = client
        .prepare_push_unregister_request(
            "device-a".into(),
            Some(" FCM ".into()),
            Some("host_1".into()),
        )
        .unwrap();
    assert_eq!(unregister.method().unwrap(), "POST");
    assert_eq!(unregister.path().unwrap(), MOBILE_PUSH_UNREGISTER_PATH);
    let spec = unregister.request().unwrap();
    assert_eq!(spec.url, server.url(MOBILE_PUSH_UNREGISTER_PATH));
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    let opened = client.open_response(&unregister, response).unwrap();
    let decoded: Value = serde_json::from_slice(&opened.body).unwrap();
    assert_eq!(decoded["data"]["deviceId"], "device-a");
    assert_eq!(decoded["data"]["transport"], "fcm");
    assert_eq!(decoded["data"]["removed"], true);
    assert_eq!(decoded["data"]["seenHostId"], "host_1");

    let bare = client
        .prepare_push_unregister_request("device-a".into(), None, None)
        .unwrap();
    let spec = bare.request().unwrap();
    let response = http_client::send(&spec);
    assert_eq!(response.status, 200);
    let opened = client.open_response(&bare, response).unwrap();
    let decoded: Value = serde_json::from_slice(&opened.body).unwrap();
    assert_eq!(decoded["data"]["deviceId"], "device-a");
    assert!(decoded["data"]["transport"].is_null());
    assert!(decoded["data"]["seenHostId"].is_null());
}
