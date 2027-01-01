//! Mobile approval-card half of the edit-then-approve contract.
//!
//! The card shows a call's arguments, lets a person change field texts, and sends the whole dictionary back only when
//! at least one text changed and every edited value fits its original JSON type. The harness restores untouched
//! masked credentials on the desktop; the cases both ends share live in `shared/config/approval_edit_vectors.json`.

use serde_json::{Map, Value};

use crate::error::CoreError;

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct ApprovalEditOutcome {
    /// Compact JSON object to return as `edited_args`, or `None` when there is no edit to send.
    pub payload_json: Option<String>,
    /// Fields whose edited text cannot be written back as the original field's JSON type.
    pub invalid_fields: Vec<String>,
}

/// The mobile card's complete decision: initial field texts + edits -> payload / invalid fields.
#[uniffi::export]
pub fn build_approval_edit_payload(
    shown_json: String,
    edits_json: String,
) -> Result<ApprovalEditOutcome, CoreError> {
    let shown: Value = serde_json::from_str(&shown_json).map_err(|err| CoreError::InvalidJson {
        detail: format!("shown arguments: {err}"),
    })?;
    let edits: Value = serde_json::from_str(&edits_json).map_err(|err| CoreError::InvalidJson {
        detail: format!("edits: {err}"),
    })?;
    let shown_object = shown.as_object().ok_or_else(|| CoreError::InvalidJson {
        detail: "shown arguments must be a JSON object".to_string(),
    })?;
    let edits_object = edits.as_object().ok_or_else(|| CoreError::InvalidJson {
        detail: "edits must be a JSON object".to_string(),
    })?;
    let mut texts: Map<String, Value> = Map::new();
    for (key, value) in shown_object {
        texts.insert(key.clone(), Value::String(stringify_entry_value(value)));
    }
    for (key, value) in edits_object {
        let text = value.as_str().ok_or_else(|| CoreError::InvalidJson {
            detail: "edit values must be strings".to_string(),
        })?;
        texts.insert(key.clone(), Value::String(text.to_string()));
    }
    let (args, invalid_fields, changed) = card_decision(shown_object, &texts);
    let payload_json = if invalid_fields.is_empty() && changed {
        Some(
            serde_json::to_string(&Value::Object(args)).map_err(|err| CoreError::Internal {
                detail: err.to_string(),
            })?,
        )
    } else {
        None
    };
    Ok(ApprovalEditOutcome {
        payload_json,
        invalid_fields,
    })
}

fn card_decision(
    shown: &Map<String, Value>,
    texts: &Map<String, Value>,
) -> (Map<String, Value>, Vec<String>, bool) {
    let mut args = Map::new();
    let mut invalid_fields = Vec::new();
    let mut changed = false;
    for (key, value) in shown {
        let initial = stringify_entry_value(value);
        let text = texts.get(key).and_then(Value::as_str);
        if text != Some(initial.as_str()) {
            changed = true;
        }
        match text {
            None => {
                args.insert(key.clone(), value.clone());
            }
            Some(text) if text == initial => {
                args.insert(key.clone(), value.clone());
            }
            Some(text) => match retype(value, text) {
                Some(typed) => {
                    args.insert(key.clone(), typed);
                }
                None => invalid_fields.push(key.clone()),
            },
        }
    }
    (args, invalid_fields, changed)
}

/// Text the editor starts with for a value: strings as-is, null as empty, other values as pretty JSON.
pub fn stringify_entry_value(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Null => String::new(),
        other => serde_json::to_string_pretty(other).unwrap_or_default(),
    }
}

fn json_kind(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}

fn retype(original: &Value, text: &str) -> Option<Value> {
    if matches!(original, Value::String(_)) {
        return Some(Value::String(text.to_string()));
    }
    let untyped = matches!(original, Value::Null);
    match serde_json::from_str::<Value>(text) {
        Ok(value) if untyped || json_kind(&value) == json_kind(original) => Some(value),
        Ok(_) => None,
        Err(_) if untyped => Some(Value::String(text.to_string())),
        Err(_) => None,
    }
}
