//! ADE SSE event DTOs: per-file code diffs and deliverable artifact cards for native mobile rendering.

use serde_json::{Map, Value};

use crate::error::CoreError;

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct FileDiffDto {
    pub message_id: Option<String>,
    pub path: String,
    pub diff: String,
    pub is_new: bool,
    pub lines_added: u32,
    pub lines_removed: u32,
    pub truncated: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct ArtifactDto {
    pub id: String,
    pub filename: String,
    pub artifact_type: String,
    pub content_type: String,
    pub size: u64,
    pub preview_url: String,
    pub download_url: String,
    pub title: Option<String>,
    pub language: Option<String>,
    pub created_at: Option<String>,
    pub short_file_id: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct ArtifactsEventDto {
    pub message_id: Option<String>,
    pub artifacts: Vec<ArtifactDto>,
}

/// Parse one decrypted SSE block for a `file_diff` event; other event types and heartbeats return `None`.
#[uniffi::export]
pub fn parse_file_diff_event(
    plaintext_event_block: String,
) -> Result<Option<FileDiffDto>, CoreError> {
    let Some(object) = event_object(&plaintext_event_block)? else {
        return Ok(None);
    };
    if object.get("type").and_then(Value::as_str) != Some("file_diff") {
        return Ok(None);
    }
    let data = object
        .get("data")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("file_diff event has no data object"))?;
    let path = required_string(data, "path")?;
    if path.trim().is_empty() {
        return Err(invalid_response("file_diff path must not be empty"));
    }
    let diff = required_string(data, "diff")?;
    let message_id = event_message_id(&object)?;
    Ok(Some(FileDiffDto {
        message_id,
        path,
        diff,
        is_new: optional_bool(data, "is_new")?.unwrap_or(false),
        lines_added: optional_count(data, "lines_added")?.unwrap_or(0),
        lines_removed: optional_count(data, "lines_removed")?.unwrap_or(0),
        truncated: optional_bool(data, "truncated")?.unwrap_or(false),
    }))
}

/// Parse one decrypted SSE block for an `artifacts` event; other event types and heartbeats return `None`.
#[uniffi::export]
pub fn parse_artifacts_event(
    plaintext_event_block: String,
) -> Result<Option<ArtifactsEventDto>, CoreError> {
    let Some(object) = event_object(&plaintext_event_block)? else {
        return Ok(None);
    };
    if object.get("type").and_then(Value::as_str) != Some("artifacts") {
        return Ok(None);
    }
    let values = object
        .get("data")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid_response("artifacts event data must be an array"))?;
    let mut artifacts = Vec::with_capacity(values.len());
    for value in values {
        let item = value
            .as_object()
            .ok_or_else(|| invalid_response("artifacts event items must be objects"))?;
        artifacts.push(artifact_dto(item)?);
    }
    let message_id = event_message_id(&object)?;
    Ok(Some(ArtifactsEventDto {
        message_id,
        artifacts,
    }))
}

fn artifact_dto(item: &Map<String, Value>) -> Result<ArtifactDto, CoreError> {
    let id = required_string(item, "id")?;
    if id.trim().is_empty() {
        return Err(invalid_response("artifact id must not be empty"));
    }
    let filename = required_string(item, "filename")?;
    if filename.trim().is_empty() {
        return Err(invalid_response("artifact filename must not be empty"));
    }
    let artifact_type = match optional_string(item, "type")? {
        Some(value) if !value.trim().is_empty() => value,
        Some(_) => return Err(invalid_response("artifact type must not be empty")),
        None => optional_string(item, "artifact_type")?
            .filter(|value| !value.trim().is_empty())
            .ok_or_else(|| invalid_response("missing string field type"))?,
    };
    Ok(ArtifactDto {
        id,
        filename,
        artifact_type,
        content_type: optional_string(item, "content_type")?
            .unwrap_or_else(|| "application/octet-stream".to_string()),
        size: optional_u64(item, "size")?.unwrap_or(0),
        preview_url: optional_string(item, "preview_url")?.unwrap_or_default(),
        download_url: optional_string(item, "download_url")?.unwrap_or_default(),
        title: optional_string(item, "title")?,
        language: optional_string(item, "language")?,
        created_at: optional_string(item, "created_at")?,
        short_file_id: optional_string(item, "short_file_id")?,
    })
}

fn event_object(block: &str) -> Result<Option<Map<String, Value>>, CoreError> {
    let mut data_lines: Vec<&str> = Vec::new();
    for raw_line in block.lines() {
        let line = raw_line.strip_suffix('\r').unwrap_or(raw_line);
        if let Some(rest) = line.strip_prefix("data:") {
            data_lines.push(rest.strip_prefix(' ').unwrap_or(rest));
        }
    }
    if data_lines.is_empty() {
        return Ok(None);
    }
    let payload = data_lines.join("\n");
    let value: Value = serde_json::from_str(&payload).map_err(|err| CoreError::InvalidJson {
        detail: format!("ade event: {err}"),
    })?;
    let object = value
        .as_object()
        .ok_or_else(|| invalid_response("event payload must be an object"))?;
    Ok(Some(object.clone()))
}

fn event_message_id(object: &Map<String, Value>) -> Result<Option<String>, CoreError> {
    match optional_string(object, "messageId")? {
        Some(value) => Ok(Some(value)),
        None => optional_string(object, "message_id"),
    }
}

fn required_string(object: &Map<String, Value>, name: &str) -> Result<String, CoreError> {
    object
        .get(name)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| invalid_response(format!("missing string field {name}")))
}

fn optional_string(object: &Map<String, Value>, name: &str) -> Result<Option<String>, CoreError> {
    match object.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(invalid_response(format!(
            "field {name} must be a string or null"
        ))),
    }
}

fn optional_bool(object: &Map<String, Value>, name: &str) -> Result<Option<bool>, CoreError> {
    match object.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(value)) => Ok(Some(*value)),
        Some(_) => Err(invalid_response(format!(
            "field {name} must be a boolean or null"
        ))),
    }
}

fn optional_u64(object: &Map<String, Value>, name: &str) -> Result<Option<u64>, CoreError> {
    match object.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(value) => value.as_u64().map(Some).ok_or_else(|| {
            invalid_response(format!("field {name} must be a non-negative integer"))
        }),
    }
}

fn optional_count(object: &Map<String, Value>, name: &str) -> Result<Option<u32>, CoreError> {
    optional_u64(object, name)?
        .map(|value| {
            u32::try_from(value)
                .map_err(|_| invalid_response(format!("field {name} exceeds u32 range")))
        })
        .transpose()
}

fn invalid_response(detail: impl Into<String>) -> CoreError {
    CoreError::InvalidResponse {
        detail: detail.into(),
    }
}
