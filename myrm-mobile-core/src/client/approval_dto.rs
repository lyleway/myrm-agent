//! Tool-approval batch DTO and parser for decrypted `tool_approval_request` SSE events.
//!
//! The harness sends `actionRequests` and `reviewConfigs` as 1:1 parallel arrays for a batch interrupt; every item
//! carries its own risk flags. Truncating to the first item would let a user approve unseen tools, so all items are
//! parsed in index order and any length mismatch fails closed.

use serde_json::{Map, Value};

use crate::error::CoreError;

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
pub struct ToolApprovalItemDto {
    pub index: u32,
    /// Per-card request id matching the web card: `<approval.requestId>` for one item, `<base>_<index>` for a batch.
    pub request_id: String,
    pub tool_name: String,
    pub args_json: String,
    pub description: String,
    pub domains: Vec<String>,
    pub allowed_decisions: Vec<String>,
    pub reason_code: Option<String>,
    pub reason_subject: Option<String>,
    pub held_for_person: bool,
    pub smart_denied: bool,
    pub hide_allow_always: bool,
    pub is_spend: bool,
    pub spend_amount: Option<String>,
    pub spend_currency: Option<String>,
    pub action_digest: Option<String>,
    pub domain_approval: bool,
    pub irreversible_destructive: bool,
    pub socially_irreversible: bool,
    pub requires_dual_insurance: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct ToolApprovalBatchDto {
    /// Server approval id from `extensions.approval.requestId` (batch base id when `batch_size > 1`).
    pub request_id: String,
    pub interrupt_id: Option<String>,
    pub chat_id: Option<String>,
    pub timeout_seconds: Option<i64>,
    pub expires_at: Option<i64>,
    pub timeout_behavior: TimeoutBehavior,
    pub display_mode: DisplayMode,
    pub batch_size: u32,
    pub items: Vec<ToolApprovalItemDto>,
}

/// Parse one decrypted SSE event block; returns `None` for events that are not `tool_approval_request`.
#[uniffi::export]
pub fn parse_tool_approval_event(
    plaintext_event_block: String,
) -> Result<Option<ToolApprovalBatchDto>, CoreError> {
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
        .filter(|items| !items.is_empty())
        .ok_or_else(|| invalid_response("actionRequests must carry at least one request"))?;
    let review_values = data
        .get("reviewConfigs")
        .and_then(Value::as_array)
        .ok_or_else(|| invalid_response("reviewConfigs must be an array"))?;
    if review_values.len() != actions.len() {
        return Err(invalid_response(
            "reviewConfigs must pair one-to-one with actionRequests",
        ));
    }
    let extensions = data
        .get("extensions")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("extensions must be an object"))?;
    let timeout = extensions.get("timeout").and_then(Value::as_object);
    let approval = extensions
        .get("approval")
        .and_then(Value::as_object)
        .ok_or_else(|| invalid_response("extensions.approval must be an object"))?;
    let base_request_id = required_string(approval, "requestId")?;
    let batch_size = u32::try_from(actions.len())
        .map_err(|_| invalid_response("approval batch is too large"))?;
    if let Some(declared) = approval.get("batchSize") {
        let declared = declared
            .as_u64()
            .ok_or_else(|| invalid_response("extensions.approval.batchSize must be an integer"))?;
        if declared != u64::from(batch_size) {
            return Err(invalid_response(
                "extensions.approval.batchSize does not match actionRequests",
            ));
        }
    }
    let timeout_behavior = match timeout
        .and_then(|fields| fields.get("behavior"))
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
    let interrupt_id = match optional_string(object, "interruptId")? {
        Some(value) => Some(value),
        None => optional_string(data, "interruptId")?,
    };
    let chat_id = match optional_string(object, "chatId")? {
        Some(value) => Some(value),
        None => optional_string(data, "chatId")?,
    };
    let mut items = Vec::with_capacity(actions.len());
    let is_batch = batch_size > 1;
    for (index, (action_value, review_value)) in actions.iter().zip(review_values).enumerate() {
        let action = action_value
            .as_object()
            .ok_or_else(|| invalid_response("actionRequests items must be objects"))?;
        let review = review_value
            .as_object()
            .ok_or_else(|| invalid_response("reviewConfigs items must be objects"))?;
        let index_u32 =
            u32::try_from(index).map_err(|_| invalid_response("approval index overflow"))?;
        let request_id = if is_batch {
            format!("{base_request_id}_{index}")
        } else {
            base_request_id.clone()
        };
        let args = action.get("args").cloned().unwrap_or(Value::Null);
        items.push(ToolApprovalItemDto {
            index: index_u32,
            request_id,
            tool_name: required_string(action, "action")?,
            args_json: serde_json::to_string(&args).map_err(|err| CoreError::Internal {
                detail: err.to_string(),
            })?,
            description: optional_string(action, "description")?.unwrap_or_default(),
            domains: string_list(action.get("domains")),
            allowed_decisions: string_list(review.get("allowedDecisions")),
            reason_code: optional_string(action, "reasonCode")?,
            reason_subject: optional_string(action, "reasonSubject")?,
            held_for_person: flag(action, review, "heldForPerson"),
            smart_denied: flag(action, review, "smartDenied"),
            hide_allow_always: flag(action, review, "hideAllowAlways"),
            is_spend: flag(action, review, "isSpend"),
            spend_amount: spend_amount(review),
            spend_currency: optional_string(review, "spendCurrency")?,
            action_digest: optional_string(review, "actionDigest")?,
            domain_approval: flag(action, review, "domainApproval"),
            irreversible_destructive: flag(action, review, "irreversibleDestructive"),
            socially_irreversible: flag(action, review, "sociallyIrreversible"),
            requires_dual_insurance: flag(action, review, "requiresDualInsurance"),
        });
    }
    Ok(Some(ToolApprovalBatchDto {
        request_id: base_request_id,
        interrupt_id,
        chat_id,
        timeout_seconds: integer(timeout.and_then(|fields| fields.get("seconds"))),
        expires_at: integer(timeout.and_then(|fields| fields.get("expiresAt"))),
        timeout_behavior,
        display_mode,
        batch_size,
        items,
    }))
}

fn invalid_response(detail: impl Into<String>) -> CoreError {
    CoreError::InvalidResponse {
        detail: detail.into(),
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

fn flag(action: &Map<String, Value>, review: &Map<String, Value>, name: &str) -> bool {
    review.get(name).and_then(Value::as_bool).unwrap_or(false)
        || action.get(name).and_then(Value::as_bool).unwrap_or(false)
}

fn spend_amount(review: &Map<String, Value>) -> Option<String> {
    review
        .get("spendAmount")
        .filter(|value| !value.is_null())
        .and_then(|value| {
            value
                .as_number()
                .map(|_| value.to_string())
                .or_else(|| value.as_str().map(str::to_string))
        })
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
