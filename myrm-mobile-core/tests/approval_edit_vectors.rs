//! All shared edit-then-approve vectors against the mobile card transformation.

mod common;

use common::json::json_equivalent;
use myrm_mobile_core::{build_approval_edit_payload, CoreError};
use serde_json::Value;

fn vectors() -> Vec<Value> {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../shared/config/approval_edit_vectors.json");
    let document: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    document["vectors"].as_array().unwrap().clone()
}

#[test]
fn every_shared_edit_vector_matches_payload_and_invalid_fields() {
    let cases = vectors();
    assert_eq!(cases.len(), 21);
    for vector in cases {
        let id = vector["id"].as_str().unwrap();
        let shown_json = serde_json::to_string(&vector["shown"]).unwrap();
        let edits_json = serde_json::to_string(&vector["edits"]).unwrap();
        let outcome = build_approval_edit_payload(shown_json, edits_json).unwrap();
        let expected_invalid: Vec<String> = vector["invalid"]
            .as_array()
            .unwrap()
            .iter()
            .map(|item| item.as_str().unwrap().to_string())
            .collect();
        assert_eq!(
            outcome.invalid_fields, expected_invalid,
            "invalid fields for {id}"
        );
        let expected_payload = &vector["payload"];
        match (&outcome.payload_json, expected_payload.is_null()) {
            (None, true) => {}
            (Some(payload), false) => {
                let actual: Value = serde_json::from_str(payload).unwrap();
                assert!(
                    json_equivalent(&actual, expected_payload),
                    "payload mismatch for {id}: actual {actual} expected {expected_payload}"
                );
            }
            (actual, expected_null) => {
                panic!("payload presence mismatch for {id}: {actual:?} vs null={expected_null}")
            }
        }
    }
}

#[test]
fn malformed_request_shapes_are_rejected() {
    assert!(matches!(
        build_approval_edit_payload("not-json".to_string(), "{}".to_string()),
        Err(CoreError::InvalidJson { .. })
    ));
    assert!(matches!(
        build_approval_edit_payload("[]".to_string(), "{}".to_string()),
        Err(CoreError::InvalidJson { .. })
    ));
    assert!(matches!(
        build_approval_edit_payload("{}".to_string(), "{\"a\":1}".to_string()),
        Err(CoreError::InvalidJson { .. })
    ));
    assert!(matches!(
        build_approval_edit_payload("{}".to_string(), "not-json".to_string()),
        Err(CoreError::InvalidJson { .. })
    ));
}

#[test]
fn native_card_preserves_exact_large_integers_and_types() {
    let outcome = build_approval_edit_payload(
        r#"{"id":1234567890123456789,"timeout":30,"flag":true,"text":"42"}"#.to_string(),
        r#"{"flag":"false","text":"100"}"#.to_string(),
    )
    .unwrap();
    assert!(outcome.invalid_fields.is_empty());
    let payload: Value = serde_json::from_str(&outcome.payload_json.unwrap()).unwrap();
    assert_eq!(payload["id"].to_string(), "1234567890123456789");
    assert_eq!(payload["timeout"], 30);
    assert_eq!(payload["flag"], false);
    assert_eq!(payload["text"], "100");

    let invalid = build_approval_edit_payload(
        r#"{"timeout":30}"#.to_string(),
        r#"{"timeout":"soon"}"#.to_string(),
    )
    .unwrap();
    assert_eq!(invalid.invalid_fields, vec!["timeout".to_string()]);
    assert_eq!(invalid.payload_json, None);
}
