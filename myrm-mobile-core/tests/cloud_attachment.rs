//! Direct-HTTPS cloud attachment upload: multipart headers, size cap and real FastAPI Form(...) interop.

mod common;

use common::http_client;
use common::python_server::PythonServer;
use common::MemoryCredentialStore;
use myrm_mobile_core::protocol::http::{HttpHeader, HttpRequestSpec};
use myrm_mobile_core::{
    attachment_max_bytes, CloudClient, CloudHostProfile, CoreError, MAX_ATTACHMENT_BYTES,
};
use serde_json::Value;

const CLOUD_TOKEN: &str = "cloud-test-token";

fn cloud_client(store: &MemoryCredentialStore) -> std::sync::Arc<CloudClient> {
    let client = CloudClient::new(
        CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "https://cp.example".into(),
        },
        Box::new(store.clone()),
    )
    .unwrap();
    client.store_bearer_token(CLOUD_TOKEN.to_string()).unwrap();
    client
}

fn header<'a>(headers: &'a [HttpHeader], name: &str) -> Option<&'a str> {
    headers
        .iter()
        .find(|header| header.name.eq_ignore_ascii_case(name))
        .map(|header| header.value.as_str())
}

#[test]
fn cloud_attachment_request_preserves_multipart_header_and_bounds() {
    assert_eq!(attachment_max_bytes(), MAX_ATTACHMENT_BYTES);
    assert_eq!(MAX_ATTACHMENT_BYTES, 50 * 1024 * 1024);
    let store = MemoryCredentialStore::new();
    let client = cloud_client(&store);

    let content = b"attachment body \xE4\xBD\xA0\xE5\xA5\xBD".to_vec();
    let spec = client
        .prepare_attachment_upload_request(
            "notes.txt".into(),
            "text/plain".into(),
            content.clone(),
            Some("chat-live".into()),
        )
        .unwrap();
    assert_eq!(spec.method, "POST");
    assert_eq!(spec.url, "https://cp.example/proxy/me/api/v1/files/upload");
    assert!(!spec.follow_redirects);
    assert_eq!(
        header(&spec.headers, "Authorization"),
        Some("Bearer cloud-test-token")
    );
    let content_type = header(&spec.headers, "Content-Type").expect("multipart content type");
    assert!(content_type.starts_with("multipart/form-data; boundary="));
    let boundary = content_type.split("boundary=").nth(1).unwrap();
    assert!(!boundary.is_empty());
    assert_eq!(header(&spec.headers, "Accept"), Some("application/json"));
    for forbidden in [
        "X-E2EE-Session",
        "X-E2EE-Pair-Token",
        "Cookie",
        "myrm_device",
    ] {
        assert_eq!(header(&spec.headers, forbidden), None);
    }
    let body = spec.body.expect("multipart body");
    let body_text = String::from_utf8_lossy(&body);
    assert!(body_text.contains("name=\"files\"; filename=\"notes.txt\""));
    assert!(body_text.contains("Content-Type: text/plain\r\n\r\n"));
    assert!(body_text.contains("name=\"chat_id\"\r\n\r\nchat-live"));
    assert!(body_text.ends_with(&format!("--{boundary}--\r\n")));
    assert!(body_text.contains("attachment body 你好"));

    let no_chat = client
        .prepare_attachment_upload_request(
            "a.bin".into(),
            "application/octet-stream".into(),
            b"x".to_vec(),
            None,
        )
        .unwrap();
    let no_chat_body = String::from_utf8_lossy(no_chat.body.as_ref().unwrap());
    assert!(!no_chat_body.contains("name=\"chat_id\""));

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

    let empty = CloudClient::new(
        CloudHostProfile {
            profile_id: "cloud-1".into(),
            control_plane_base_url: "https://cp.example".into(),
        },
        Box::new(MemoryCredentialStore::new()),
    )
    .unwrap();
    assert!(matches!(
        empty.prepare_attachment_upload_request(
            "a.txt".into(),
            "text/plain".into(),
            b"x".to_vec(),
            None,
        ),
        Err(CoreError::InvalidRequest { .. })
    ));
}

#[test]
fn cloud_attachment_roundtrips_through_real_fastapi_form_parser() {
    let server = PythonServer::start();
    let store = MemoryCredentialStore::new();
    let client = cloud_client(&store);
    let content = b"attachment body \xE4\xBD\xA0\xE5\xA5\xBD".to_vec();
    let spec = client
        .prepare_attachment_upload_request(
            "notes.txt".into(),
            "text/plain".into(),
            content.clone(),
            Some("chat-live".into()),
        )
        .unwrap();
    // The core only builds HTTPS cloud requests; the test talks plain HTTP to the loopback FastAPI server while
    // preserving every header/body byte the real transport would send.
    let rewritten = HttpRequestSpec {
        method: spec.method.clone(),
        url: server.url("/proxy/me/api/v1/files/upload"),
        headers: spec.headers.clone(),
        body: spec.body.clone(),
        follow_redirects: spec.follow_redirects,
    };
    let response = http_client::send(&rewritten);
    assert_eq!(
        response.status,
        200,
        "FastAPI Form(...) must accept the multipart request: {}",
        String::from_utf8_lossy(&response.body)
    );
    let decoded: Value = serde_json::from_slice(&response.body).unwrap();
    let data = &decoded["data"];
    assert_eq!(data["uploaded_count"], 1);
    assert_eq!(data["chat_id"], "chat-live");
    assert_eq!(data["files"][0]["file_name"], "notes.txt");
    assert_eq!(data["files"][0]["content_type"], "text/plain");
    assert_eq!(
        data["files"][0]["content"],
        String::from_utf8(content.clone()).unwrap()
    );
    assert_eq!(data["files"][0]["size"], content.len());
    assert!(!String::from_utf8_lossy(&response.body).contains(CLOUD_TOKEN));

    // A request without the bounded multipart content type would be rejected by FastAPI (422), proving the interop
    // test exercises real Form(...) parsing rather than a hand-written body reader.
    let raw_only = HttpRequestSpec {
        method: "POST".into(),
        url: server.url("/proxy/me/api/v1/files/upload"),
        headers: vec![HttpHeader {
            name: "Authorization".into(),
            value: "Bearer cloud-test-token".into(),
        }],
        body: Some(b"not multipart".to_vec()),
        follow_redirects: false,
    };
    assert_eq!(http_client::send(&raw_only).status, 422);
}
