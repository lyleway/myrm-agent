//! ADE SSE event DTO parsing: file_diff and artifacts events.

use myrm_mobile_core::{parse_artifacts_event, parse_file_diff_event, CoreError};

#[test]
fn file_diff_event_parses_full_payload_and_optional_message_id() {
    let block = concat!(
        "data: {\"type\":\"file_diff\",\"messageId\":\"msg-1\",\"data\":{",
        "\"path\":\"src/main.rs\",\"diff\":\"@@ -1 +1 @@\\n-old\\n+new\\n\",",
        "\"is_new\":false,\"lines_added\":1,\"lines_removed\":1,\"truncated\":true}}",
    );
    let dto = parse_file_diff_event(block.to_string())
        .unwrap()
        .expect("file_diff event");
    assert_eq!(dto.message_id.as_deref(), Some("msg-1"));
    assert_eq!(dto.path, "src/main.rs");
    assert_eq!(dto.diff, "@@ -1 +1 @@\n-old\n+new\n");
    assert!(!dto.is_new);
    assert_eq!(dto.lines_added, 1);
    assert_eq!(dto.lines_removed, 1);
    assert!(dto.truncated);

    let minimal = concat!(
        "data: {\"type\":\"file_diff\",\"message_id\":\"msg-2\",",
        "\"data\":{\"path\":\"new.txt\",\"diff\":\"+hello\"}}",
    );
    let dto = parse_file_diff_event(minimal.to_string())
        .unwrap()
        .expect("minimal file_diff");
    assert_eq!(dto.message_id.as_deref(), Some("msg-2"));
    assert_eq!(dto.path, "new.txt");
    assert!(!dto.is_new);
    assert_eq!(dto.lines_added, 0);
    assert_eq!(dto.lines_removed, 0);
    assert!(!dto.truncated);
}

#[test]
fn file_diff_event_ignores_other_types_and_rejects_malformed_payloads() {
    for other in [
        "data: {\"type\":\"text\",\"data\":\"hi\"}\n\n",
        ": keepalive\n\n",
        "data: {\"type\":\"artifacts\",\"data\":[]}\n\n",
    ] {
        assert_eq!(parse_file_diff_event(other.to_string()).unwrap(), None);
    }
    for bad in [
        "data: not-json\n\n",
        "data: []\n\n",
        "data: {\"type\":\"file_diff\"}\n\n",
        "data: {\"type\":\"file_diff\",\"data\":{\"path\":\"a\"}}\n\n",
        "data: {\"type\":\"file_diff\",\"data\":{\"path\":\"  \",\"diff\":\"x\"}}\n\n",
        "data: {\"type\":\"file_diff\",\"data\":{\"path\":\"a\",\"diff\":\"x\",\"is_new\":\"yes\"}}\n\n",
        "data: {\"type\":\"file_diff\",\"data\":{\"path\":\"a\",\"diff\":\"x\",\"lines_added\":-1}}\n\n",
        "data: {\"type\":\"file_diff\",\"data\":{\"path\":\"a\",\"diff\":\"x\",\"lines_removed\":\"2\"}}\n\n",
        "data: {\"type\":\"file_diff\",\"data\":{\"path\":\"a\",\"diff\":\"x\",\"lines_added\":4294967296}}\n\n",
    ] {
        assert!(
            matches!(parse_file_diff_event(bad.to_string()), Err(CoreError::InvalidResponse { .. }) | Err(CoreError::InvalidJson { .. })),
            "payload {bad:?} must fail"
        );
    }
}

#[test]
fn artifacts_event_parses_cards_without_exposing_host_file_path() {
    let block = concat!(
        "data: {\"type\":\"artifacts\",\"messageId\":\"msg-9\",\"data\":[",
        "{\"id\":\"file-1\",\"filename\":\"report.pdf\",\"type\":\"pdf\",\"content_type\":\"application/pdf\",",
        "\"size\":12345,\"preview_url\":\"/api/v1/chats/c1/artifacts/file-1/content\",",
        "\"download_url\":\"/api/v1/chats/c1/artifacts/file-1/content?download=1\",",
        "\"language\":null,\"created_at\":\"2027-01-01T00:00:00Z\",\"file_path\":\"/home/user/secret/report.pdf\",",
        "\"short_file_id\":\"@file_001\"},",
        "{\"id\":\"file-2\",\"filename\":\"app.ts\",\"artifact_type\":\"code\",\"title\":\"App\",",
        "\"language\":\"typescript\"}]}",
    );
    let event = parse_artifacts_event(block.to_string())
        .unwrap()
        .expect("artifacts event");
    assert_eq!(event.message_id.as_deref(), Some("msg-9"));
    assert_eq!(event.artifacts.len(), 2);
    let first = &event.artifacts[0];
    assert_eq!(first.id, "file-1");
    assert_eq!(first.filename, "report.pdf");
    assert_eq!(first.artifact_type, "pdf");
    assert_eq!(first.content_type, "application/pdf");
    assert_eq!(first.size, 12345);
    assert_eq!(
        first.preview_url,
        "/api/v1/chats/c1/artifacts/file-1/content"
    );
    assert!(first.download_url.contains("download=1"));
    assert_eq!(first.short_file_id.as_deref(), Some("@file_001"));
    assert_eq!(first.created_at.as_deref(), Some("2027-01-01T00:00:00Z"));
    let second = &event.artifacts[1];
    assert_eq!(second.artifact_type, "code");
    assert_eq!(second.content_type, "application/octet-stream");
    assert_eq!(second.size, 0);
    assert_eq!(second.title.as_deref(), Some("App"));
    assert_eq!(second.language.as_deref(), Some("typescript"));
    assert_eq!(second.preview_url, "");
    assert_eq!(second.download_url, "");
}

#[test]
fn artifacts_event_rejects_malformed_items_and_ignores_other_events() {
    for other in [
        "data: {\"type\":\"file_diff\",\"data\":{\"path\":\"a\",\"diff\":\"b\"}}\n\n",
        ": ping\n\n",
    ] {
        assert_eq!(parse_artifacts_event(other.to_string()).unwrap(), None);
    }
    for bad in [
        "data: not-json\n\n",
        "data: {\"type\":\"artifacts\"}\n\n",
        "data: {\"type\":\"artifacts\",\"data\":{}}\n\n",
        "data: {\"type\":\"artifacts\",\"data\":[1]}\n\n",
        "data: {\"type\":\"artifacts\",\"data\":[{\"filename\":\"a\",\"type\":\"code\"}]}\n\n",
        "data: {\"type\":\"artifacts\",\"data\":[{\"id\":\"f\",\"filename\":\"a\"}]}\n\n",
        "data: {\"type\":\"artifacts\",\"data\":[{\"id\":\"f\",\"filename\":\"a\",\"type\":\"code\",\"size\":-1}]}\n\n",
        "data: {\"type\":\"artifacts\",\"data\":[{\"id\":\"f\",\"filename\":\"a\",\"type\":\"code\",\"title\":5}]}\n\n",
        "data: {\"type\":\"artifacts\",\"data\":[{\"id\":\" \",\"filename\":\"a\",\"type\":\"code\"}]}\n\n",
    ] {
        assert!(
            matches!(parse_artifacts_event(bad.to_string()), Err(CoreError::InvalidResponse { .. }) | Err(CoreError::InvalidJson { .. })),
            "payload {bad:?} must fail"
        );
    }
}
