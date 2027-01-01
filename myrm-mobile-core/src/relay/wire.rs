//! Relay wire codec (`myrm-relay.v1`) matching `shared/config/relay_wire_vectors.json` byte for byte.
//!
//! Phones themselves only speak HTTP to the relay; this codec keeps the shared contract exercised from the same
//! Rust core so future diagnostics or a native relay inspector cannot drift from the daemon and relay ends.

use serde_json::{Map, Value};
use std::fmt::Write as _;

use crate::error::CoreError;

pub const SUBPROTOCOL: &str = "myrm-relay.v1";
pub const MAX_CHUNK: usize = 64 * 1024;
pub const WINDOW: u32 = 256 * 1024;
pub const MAX_CONTROL_BYTES: usize = 64 * 1024;
pub const FRAME_HEADER_BYTES: usize = 5;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Kind {
    Open = 1,
    Data = 2,
    End = 3,
    Head = 4,
    Reset = 5,
    Credit = 6,
}

impl Kind {
    pub fn from_byte(byte: u8) -> Result<Self, CoreError> {
        match byte {
            1 => Ok(Self::Open),
            2 => Ok(Self::Data),
            3 => Ok(Self::End),
            4 => Ok(Self::Head),
            5 => Ok(Self::Reset),
            6 => Ok(Self::Credit),
            other => Err(protocol_error(format!("Unknown frame kind {other}"))),
        }
    }

    pub fn from_name(name: &str) -> Result<Self, CoreError> {
        match name {
            "OPEN" => Ok(Self::Open),
            "DATA" => Ok(Self::Data),
            "END" => Ok(Self::End),
            "HEAD" => Ok(Self::Head),
            "RESET" => Ok(Self::Reset),
            "CREDIT" => Ok(Self::Credit),
            other => Err(protocol_error(format!("Unknown frame kind {other}"))),
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Open => "OPEN",
            Self::Data => "DATA",
            Self::End => "END",
            Self::Head => "HEAD",
            Self::Reset => "RESET",
            Self::Credit => "CREDIT",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Frame {
    pub kind: Kind,
    pub stream: u32,
    pub payload: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OpenRequest {
    pub method: String,
    pub target: String,
    pub headers: Vec<(String, String)>,
    pub peer: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResponseHead {
    pub status: u16,
    pub headers: Vec<(String, String)>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Reset {
    pub code: String,
    pub message: String,
}

pub fn encode_frame(frame: &Frame) -> Vec<u8> {
    let mut out = Vec::with_capacity(FRAME_HEADER_BYTES + frame.payload.len());
    out.push(frame.kind as u8);
    out.extend_from_slice(&frame.stream.to_be_bytes());
    out.extend_from_slice(&frame.payload);
    out
}

pub fn decode_frame(raw: &[u8]) -> Result<Frame, CoreError> {
    if raw.len() < FRAME_HEADER_BYTES {
        return Err(protocol_error("Frame is shorter than its header"));
    }
    let kind = Kind::from_byte(raw[0])?;
    let stream = u32::from_be_bytes([raw[1], raw[2], raw[3], raw[4]]);
    Ok(Frame {
        kind,
        stream,
        payload: raw[FRAME_HEADER_BYTES..].to_vec(),
    })
}

pub fn encode_open(request: &OpenRequest) -> Vec<u8> {
    let mut headers_json = String::from("[");
    for (index, (name, value)) in request.headers.iter().enumerate() {
        if index > 0 {
            headers_json.push(',');
        }
        headers_json.push('[');
        write_json_string(&mut headers_json, name);
        headers_json.push(',');
        write_json_string(&mut headers_json, value);
        headers_json.push(']');
    }
    headers_json.push(']');
    let mut json = String::from("{\"headers\":");
    json.push_str(&headers_json);
    json.push_str(",\"method\":");
    write_json_string(&mut json, &request.method);
    json.push_str(",\"peer\":");
    write_json_string(&mut json, &request.peer);
    json.push_str(",\"target\":");
    write_json_string(&mut json, &request.target);
    json.push('}');
    json.into_bytes()
}

pub fn parse_open(payload: &[u8]) -> Result<OpenRequest, CoreError> {
    let fields = parse_object(payload)?;
    Ok(OpenRequest {
        method: string_field(&fields, "method")?,
        target: string_field(&fields, "target")?,
        headers: headers_field(&fields)?,
        peer: string_field(&fields, "peer")?,
    })
}

pub fn encode_head(head: &ResponseHead) -> Vec<u8> {
    let mut headers_json = String::from("[");
    for (index, (name, value)) in head.headers.iter().enumerate() {
        if index > 0 {
            headers_json.push(',');
        }
        headers_json.push('[');
        write_json_string(&mut headers_json, name);
        headers_json.push(',');
        write_json_string(&mut headers_json, value);
        headers_json.push(']');
    }
    headers_json.push(']');
    let mut json = String::from("{\"headers\":");
    json.push_str(&headers_json);
    write!(&mut json, ",\"status\":{}", head.status).expect("writing to a String cannot fail");
    json.push('}');
    json.into_bytes()
}

pub fn parse_head(payload: &[u8]) -> Result<ResponseHead, CoreError> {
    let fields = parse_object(payload)?;
    let status_value = fields
        .get("status")
        .ok_or_else(|| protocol_error("Field 'status' must be an HTTP status code"))?;
    if status_value.is_boolean() {
        return Err(protocol_error("Field 'status' must be an HTTP status code"));
    }
    let status = status_value
        .as_u64()
        .filter(|value| (100..=599).contains(value))
        .ok_or_else(|| protocol_error("Field 'status' must be an HTTP status code"))?;
    Ok(ResponseHead {
        status: status as u16,
        headers: headers_field(&fields)?,
    })
}

pub fn encode_reset(reset: &Reset) -> Vec<u8> {
    let mut json = String::from("{\"code\":");
    write_json_string(&mut json, &reset.code);
    json.push_str(",\"message\":");
    write_json_string(&mut json, &reset.message);
    json.push('}');
    json.into_bytes()
}

pub fn parse_reset(payload: &[u8]) -> Result<Reset, CoreError> {
    let fields = parse_object(payload)?;
    Ok(Reset {
        code: string_field(&fields, "code")?,
        message: string_field(&fields, "message")?,
    })
}

pub fn encode_credit(amount: u32) -> Vec<u8> {
    amount.to_be_bytes().to_vec()
}

pub fn parse_credit(payload: &[u8]) -> Result<u32, CoreError> {
    let bytes: [u8; 4] = payload
        .try_into()
        .map_err(|_| protocol_error("Credit must be one u32"))?;
    Ok(u32::from_be_bytes(bytes))
}

fn parse_object(payload: &[u8]) -> Result<Map<String, Value>, CoreError> {
    let parsed: Value = serde_json::from_slice(payload)
        .map_err(|_| protocol_error("Control payload is not JSON"))?;
    parsed
        .as_object()
        .cloned()
        .ok_or_else(|| protocol_error("Control payload is not an object"))
}

fn string_field(fields: &Map<String, Value>, name: &str) -> Result<String, CoreError> {
    fields
        .get(name)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| protocol_error(format!("Field '{name}' must be a string")))
}

fn headers_field(fields: &Map<String, Value>) -> Result<Vec<(String, String)>, CoreError> {
    let value = fields
        .get("headers")
        .ok_or_else(|| protocol_error("Headers must be a list"))?;
    let items = value
        .as_array()
        .ok_or_else(|| protocol_error("Headers must be a list"))?;
    let mut headers = Vec::with_capacity(items.len());
    for item in items {
        let pair = item
            .as_array()
            .ok_or_else(|| protocol_error("Header must be a [name, value] pair"))?;
        if pair.len() != 2 {
            return Err(protocol_error("Header must be a [name, value] pair"));
        }
        let name = pair[0]
            .as_str()
            .ok_or_else(|| protocol_error("Header must be a [name, value] pair"))?;
        let value = pair[1]
            .as_str()
            .ok_or_else(|| protocol_error("Header must be a [name, value] pair"))?;
        headers.push((name.to_string(), value.to_string()));
    }
    Ok(headers)
}

/// JSON string escaping matching Python's `json.dumps(..., ensure_ascii=True)` for the shared vectors.
fn write_json_string(out: &mut String, value: &str) {
    out.push('"');
    for character in value.chars() {
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            ch if (ch as u32) < 0x20 => {
                write!(out, "\\u{:04x}", ch as u32).expect("writing to a String cannot fail");
            }
            ch if (ch as u32) > 0x7f => {
                let codepoint = ch as u32;
                if codepoint <= 0xffff {
                    write!(out, "\\u{codepoint:04x}").expect("writing to a String cannot fail");
                } else {
                    let adjusted = codepoint - 0x10000;
                    let high = 0xd800 + (adjusted >> 10);
                    let low = 0xdc00 + (adjusted & 0x3ff);
                    write!(out, "\\u{high:04x}\\u{low:04x}")
                        .expect("writing to a String cannot fail");
                }
            }
            ch => out.push(ch),
        }
    }
    out.push('"');
}

fn protocol_error(detail: impl Into<String>) -> CoreError {
    CoreError::RelayProtocol {
        detail: detail.into(),
    }
}
