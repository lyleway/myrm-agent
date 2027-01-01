//! Shared app-manifest vectors against the Rust transformation.

mod common;

use common::json::json_equivalent;
use myrm_mobile_core::build_app_manifest_json;
use serde_json::Value;

#[test]
fn every_manifest_vector_matches_expected_json_or_null() {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../shared/config/app_manifest_vectors.json");
    let document: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let cases = document["cases"].as_array().unwrap();
    assert_eq!(cases.len(), 10);
    for case in cases {
        let artifact_id = case["artifactId"].as_str().unwrap().to_string();
        let raw_name = case["rawName"].as_str().map(str::to_string);
        let expected = &case["expected"];
        let actual = build_app_manifest_json(artifact_id.clone(), raw_name.clone());
        if expected.is_null() {
            assert_eq!(actual, None, "artifact_id {artifact_id:?} must be rejected");
            continue;
        }
        let actual_json: Value = serde_json::from_str(
            &actual.unwrap_or_else(|| panic!("missing manifest for {artifact_id:?}")),
        )
        .unwrap();
        assert!(
            json_equivalent(&actual_json, expected),
            "manifest mismatch for {artifact_id:?}: {actual_json} vs {expected}"
        );
    }
}
