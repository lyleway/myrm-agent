//! Session, turn and approval DTOs exposed to native shells, with parsers for the desktop's wire payloads.

use serde_json::Value;

use crate::error::CoreError;

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct SessionStateDto {
    pub established: bool,
    pub generation: u64,
    pub session_id_prefix: Option<String>,
    pub server_public_key_b64: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, uniffi::Enum)]
pub enum TimeoutBehavior {
    Deny,
    Allow,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, uniffi::Enum)]
pub enum DisplayMode {
    Approval,
    Handover,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct ToolApprovalRequestDto {
    pub request_id: String,
    pub interrupt_id: Option<String>,
    pub chat_id: Option<String>,
    pub tool_name: String,
    pub args_json: String,
    pub description: String,
    pub domains: Vec<String>,
    pub allowed_decisions: Vec<String>,
    pub timeout_seconds: Option<i64>,
    pub expires_at: Option<i64>,
    pub timeout_behavior: TimeoutBehavior,
    pub display_mode: DisplayMode,
    pub held_for_person: bool,
    pub smart_denied: bool,
    pub hide_allow_always: bool,
    pub is_spend: bool,
    pub spend_amount: Option<String>,
    pub spend_currency: Option<String>,
    pub action_digest: Option<String>,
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

/// Parse one decrypted SSE event block; returns `None` for events that are not `tool_approval_request`.
#[uniffi::export]
pub fn parse_tool_approval_event(
    plaintext_event_block: String,
) -> Result<Option<ToolApprovalRequestDto>, CoreError> {
    let mut data_lines: Vec<&str> = Vec::new();
    for raw_line in plaintext_event_block.lines() {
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
        detail: format!("approval event: {err}"),
    })?;
    let object = value
        .as_object()
        .ok_or_else(|| invalid_response("event payload must be an object"))?;
    if object.get("type").and_then(Value::as_str) != Some("tool_approval_request") {
        return Ok(None);
    }
    let data = object
        .get("data")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("tool_approval_request has no data object"))?;
    let actions = data
        .get("actionRequests")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid_response("actionRequests must be an array"))?;
    let action = actions
        .first()
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("actionRequests must carry one request"))?;
    let reviews = data
        .get("reviewConfigs")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let review = reviews.first().and_then(Value::as_object);
    let extensions = data
        .get("extensions")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("extensions must be an object"))?;
    let timeout = extensions.get("timeout").and_then(Value::as_object);
    let approval = extensions
        .get("approval")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("extensions.approval must be an object"))?;
    let timeout_behavior = match timeout
        .and_then(|object| object.get("behavior"))
        .and_then(Value::as_str)
    {
        Some("allow") => TimeoutBehavior::Allow,
        Some("deny") | None => TimeoutBehavior::Deny,
        Some(other) => {
            return Err(invalid_response(format!(
                "unknown timeout behavior {other}"
            )))
        }
    };
    let display_mode = match extensions.get("displayMode").and_then(Value::as_str) {
        Some("handover") => DisplayMode::Handover,
        Some("approval") | None => DisplayMode::Approval,
        Some(other) => return Err(invalid_response(format!("unknown display mode {other}"))),
    };
    let args = action.get("args").cloned().unwrap_or(Value::Null);
    let interrupt_id = match optional_string(object, "interruptId")? {
        Some(value) => Some(value),
        None => optional_string(data, "interruptId")?,
    };
    let chat_id = match optional_string(object, "chatId")? {
        Some(value) => Some(value),
        None => optional_string(data, "chatId")?,
    };
    Ok(Some(ToolApprovalRequestDto {
        request_id: required_string(approval, "requestId")?,
        interrupt_id,
        chat_id,
        tool_name: required_string(action, "action")?,
        args_json: serde_json::to_string(&args).map_err(|err| CoreError::Internal {
            detail: err.to_string(),
        })?,
        description: optional_string(action, "description")?.unwrap_or_default(),
        domains: string_list(action.get("domains")),
        allowed_decisions: string_list(review.and_then(|object| object.get("allowedDecisions"))),
        timeout_seconds: integer(optional_field(timeout, "seconds")),
        expires_at: integer(optional_field(timeout, "expiresAt")),
        timeout_behavior,
        display_mode,
        held_for_person: optional_bool(review, "heldForPerson"),
        smart_denied: optional_bool(review, "smartDenied"),
        hide_allow_always: optional_bool(review, "hideAllowAlways"),
        is_spend: optional_bool(review, "isSpend"),
        spend_amount: optional_field(review, "spendAmount").and_then(|value| {
            value
                .as_number()
                .map(|_| value.to_string())
                .or_else(|| value.as_str().map(str::to_string))
        }),
        spend_currency: optional_string_opt(review, "spendCurrency"),
        action_digest: optional_string_opt(review, "actionDigest"),
    }))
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

fn optional_field<'a>(
    object: Option<&'a serde_json::Map<String, Value>>,
    name: &str,
) -> Option<&'a Value> {
    object
        .and_then(|fields| fields.get(name))
        .filter(|value| !value.is_null())
}

fn optional_string_opt(
    object: Option<&serde_json::Map<String, Value>>,
    name: &str,
) -> Option<String> {
    optional_field(object, name).and_then(|value| value.as_str().map(str::to_string))
}

fn optional_bool(object: Option<&serde_json::Map<String, Value>>, name: &str) -> bool {
    optional_field(object, name)
        .and_then(Value::as_bool)
        .unwrap_or(false)
}

fn integer(value: Option<&Value>) -> Option<i64> {
    let value = value?;
    value.as_i64().or_else(|| {
        value
            .as_f64()
            .filter(|number| number.is_finite())
            .map(|number| number as i64)
    })
}

fn string_list(value: Option<&Value>) -> Vec<String> {
    value
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

fn invalid_response(detail: impl Into<String>) -> CoreError {
    CoreError::InvalidResponse {
        detail: detail.into(),
    }
}
