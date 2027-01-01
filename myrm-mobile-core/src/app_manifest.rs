//! Shared app-web-manifest transformation matching `shared/config/app_manifest_vectors.json`.
//!
//! Kept in the core so native shells rendering installed apps word their manifest identically to the server and
//! browser; the transformation is pure and accepts only an id plus a display name.

use serde_json::{json, Value};
use unicode_general_category::{get_general_category, GeneralCategory};

const NAME_MAX: usize = 45;
const SHORT_NAME_MAX: usize = 12;
const FALLBACK_NAME: &str = "MyrmAgent";

/// Build the manifest JSON for a valid app id, or `None` for an id that cannot name an app.
#[uniffi::export]
pub fn build_app_manifest_json(artifact_id: String, raw_name: Option<String>) -> Option<String> {
    build_app_manifest_json_str(&artifact_id, raw_name.as_deref())
}

pub fn build_app_manifest_json_str(artifact_id: &str, raw_name: Option<&str>) -> Option<String> {
    if !valid_artifact_id(artifact_id) {
        return None;
    }
    let name = clean_name(raw_name);
    let scope = format!("/apps/{artifact_id}/");
    let short_name: String = name.chars().take(SHORT_NAME_MAX).collect();
    let manifest = json!({
        "id": scope,
        "name": name,
        "short_name": short_name,
        "start_url": format!("{scope}?mode=focused"),
        "scope": scope,
        "display": "standalone",
        "background_color": "#0a0a0a",
        "theme_color": "#0a0a0a",
        "icons": default_icons(),
    });
    serde_json::to_string(&manifest).ok()
}

fn default_icons() -> Value {
    json!([
        {
            "src": "/icons/icon-192x192.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any maskable"
        },
        {
            "src": "/icons/icon-512x512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any maskable"
        }
    ])
}

fn valid_artifact_id(artifact_id: &str) -> bool {
    (1..=64).contains(&artifact_id.len())
        && artifact_id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
}

fn clean_name(raw_name: Option<&str>) -> String {
    let mut collapsed = String::new();
    let mut pending_space = false;
    for character in raw_name.unwrap_or("").chars() {
        let is_hidden = matches!(
            get_general_category(character),
            GeneralCategory::Control | GeneralCategory::Format
        );
        if is_hidden || character.is_whitespace() {
            pending_space = true;
            continue;
        }
        if pending_space && !collapsed.is_empty() {
            collapsed.push(' ');
        }
        pending_space = false;
        collapsed.push(character);
    }
    let name: String = collapsed.chars().take(NAME_MAX).collect();
    if name.is_empty() {
        FALLBACK_NAME.to_string()
    } else {
        name
    }
}
