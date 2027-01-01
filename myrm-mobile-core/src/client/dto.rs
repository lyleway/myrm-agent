//! Session, turn and mobile-hub DTOs exposed to native shells, with parsers for the desktop's wire payloads.

use serde_json::Value;

use crate::error::CoreError;

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct SessionStateDto {
    pub established: bool,
    pub generation: u64,
    pub session_id_prefix: Option<String>,
    pub server_public_key_b64: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, uniffi::Record)]
pub struct TurnStateDto {
    pub running: bool,
    pub awaiting_approval: bool,
}

#[derive(Debug, Clone, PartialEq, uniffi::Record)]
pub struct ActiveSessionDto {
    pub chat_id: String,
    pub agent_id: Option<String>,
    pub agent_type: String,
    pub agent_name: Option<String>,
    pub elapsed_seconds: f64,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct RecentSessionDto {
    pub chat_id: String,
    pub title: Option<String>,
    pub agent_id: Option<String>,
    pub agent_name: Option<String>,
    pub updated_at: String,
}

#[derive(Debug, Clone, PartialEq, uniffi::Record)]
pub struct MobileHubSessionsDto {
    pub active_sessions: Vec<ActiveSessionDto>,
    pub recent_sessions: Vec<RecentSessionDto>,
    pub max_concurrent: i64,
    pub available_slots: i64,
    pub curtain_available: bool,
    pub curtain_active: bool,
}

#[uniffi::export]
pub fn parse_turn_state_response(json: String) -> Result<TurnStateDto, CoreError> {
    parse_turn_state_response_str(&json)
}

pub fn parse_turn_state_response_str(json: &str) -> Result<TurnStateDto, CoreError> {
    let value = parse_json_object(json)?;
    let data = data_object(&value)?;
    Ok(TurnStateDto {
        running: required_bool(data, "running")?,
        awaiting_approval: required_bool(data, "awaitingApproval")?,
    })
}

#[uniffi::export]
pub fn parse_mobile_sessions_response(json: String) -> Result<MobileHubSessionsDto, CoreError> {
    parse_mobile_sessions_response_str(&json)
}

pub fn parse_mobile_sessions_response_str(json: &str) -> Result<MobileHubSessionsDto, CoreError> {
    let value = parse_json_object(json)?;
    let data = data_object(&value)?;
    let active_values = data
        .get("activeSessions")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid_response("activeSessions must be an array"))?;
    let recent_values = data
        .get("recentSessions")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid_response("recentSessions must be an array"))?;
    let mut active_sessions = Vec::with_capacity(active_values.len());
    for item in active_values {
        let object = item
            .as_object()
            .ok_or_else(|| invalid_response("active session must be an object"))?;
        active_sessions.push(ActiveSessionDto {
            chat_id: required_string(object, "chatId")?,
            agent_id: optional_string(object, "agentId")?,
            agent_type: required_string(object, "agentType")?,
            agent_name: optional_string(object, "agentName")?,
            elapsed_seconds: object
                .get("elapsedSeconds")
                .and_then(Value::as_f64)
                .unwrap_or(0.0),
        });
    }
    let mut recent_sessions = Vec::with_capacity(recent_values.len());
    for item in recent_values {
        let object = item
            .as_object()
            .ok_or_else(|| invalid_response("recent session must be an object"))?;
        recent_sessions.push(RecentSessionDto {
            chat_id: required_string(object, "chatId")?,
            title: optional_string(object, "title")?,
            agent_id: optional_string(object, "agentId")?,
            agent_name: optional_string(object, "agentName")?,
            updated_at: object
                .get("updatedAt")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string(),
        });
    }
    let curtain = data.get("curtain").and_then(Value::as_object);
    Ok(MobileHubSessionsDto {
        active_sessions,
        recent_sessions,
        max_concurrent: data
            .get("maxConcurrent")
            .and_then(Value::as_i64)
            .unwrap_or(0),
        available_slots: data
            .get("availableSlots")
            .and_then(Value::as_i64)
            .unwrap_or(0),
        curtain_available: curtain
            .and_then(|object| object.get("available"))
            .and_then(Value::as_bool)
            .unwrap_or(false),
        curtain_active: curtain
            .and_then(|object| object.get("active"))
            .and_then(Value::as_bool)
            .unwrap_or(false),
    })
}

fn parse_json_object(json: &str) -> Result<Value, CoreError> {
    let value: Value = serde_json::from_str(json).map_err(|err| CoreError::InvalidJson {
        detail: err.to_string(),
    })?;
    if !value.is_object() {
        return Err(invalid_response("payload must be a JSON object"));
    }
    Ok(value)
}

fn data_object(value: &Value) -> Result<&serde_json::Map<String, Value>, CoreError> {
    value
        .get("data")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("response has no data object"))
}

fn required_string(
    object: &serde_json::Map<String, Value>,
    name: &str,
) -> Result<String, CoreError> {
    object
        .get(name)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| invalid_response(format!("missing string field {name}")))
}

fn optional_string(
    object: &serde_json::Map<String, Value>,
    name: &str,
) -> Result<Option<String>, CoreError> {
    match object.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(invalid_response(format!(
            "field {name} must be a string or null"
        ))),
    }
}

fn required_bool(object: &serde_json::Map<String, Value>, name: &str) -> Result<bool, CoreError> {
    object
        .get(name)
        .and_then(Value::as_bool)
        .ok_or_else(|| invalid_response(format!("missing boolean field {name}")))
}

fn invalid_response(detail: impl Into<String>) -> CoreError {
    CoreError::InvalidResponse {
        detail: detail.into(),
    }
}
