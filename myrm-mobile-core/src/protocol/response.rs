//! Opening responses of sealed requests and classifying plain pre-handler answers.

use crate::crypto::{parse_envelope, E2EESession, FrameContext, FrameKind};
use crate::error::CoreError;
use crate::protocol::constants::{
    is_bodyless_status, is_ok_status, is_write_method, E2EE_CONTENT_TYPE, E2EE_CONTENT_TYPE_PLAIN,
};
use crate::protocol::http::{
    header_value, is_session_unknown_body, is_upgrade_body, media_type, HttpHeader, HttpResponse,
};
use crate::protocol::sse::decode_event_stream_body;

#[derive(Debug, Clone, Copy, PartialEq, Eq, uniffi::Enum)]
pub enum ResponseKind {
    Json,
    Plain,
    EventStream,
    SessionUnknown,
    UpgradeRequired,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct DecodedEvent {
    pub plaintext: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq, uniffi::Record)]
pub struct OpenedResponse {
    pub status: u16,
    pub kind: ResponseKind,
    pub headers: Vec<HttpHeader>,
    pub body: Vec<u8>,
    pub events: Vec<DecodedEvent>,
}

pub fn open_sealed_response(
    session: &E2EESession,
    context: &FrameContext,
    method: &str,
    response: &HttpResponse,
) -> Result<OpenedResponse, CoreError> {
    let status = response.status;
    if matches!(status, 301 | 302 | 303 | 307 | 308) && is_write_method(method) {
        return Err(CoreError::RedirectForbidden { status });
    }
    let media = media_type(&response.headers);
    if media.as_deref() == Some(E2EE_CONTENT_TYPE) {
        let raw = std::str::from_utf8(&response.body).map_err(|_| CoreError::InvalidEnvelope {
            detail: "Invalid encrypted JSON body".to_string(),
        })?;
        let frame = parse_envelope(raw)?;
        let plaintext = session.open(FrameKind::Json, context, &frame)?;
        return Ok(OpenedResponse {
            status,
            kind: ResponseKind::Json,
            headers: filtered_json_headers(&response.headers),
            body: plaintext,
            events: Vec::new(),
        });
    }
    if media.as_deref() == Some("text/event-stream")
        && is_ok_status(status)
        && !response.body.is_empty()
    {
        let plaintexts = decode_event_stream_body(session, context, &response.body)?;
        let events = plaintexts
            .into_iter()
            .map(|plaintext| DecodedEvent { plaintext })
            .collect();
        return Ok(OpenedResponse {
            status,
            kind: ResponseKind::EventStream,
            headers: filtered_stream_headers(&response.headers),
            body: Vec::new(),
            events,
        });
    }
    if status == 426
        && (header_value(&response.headers, "upgrade")
            .is_some_and(|value| value.to_ascii_lowercase().starts_with("myrm-e2ee/"))
            || is_upgrade_body(&response.body))
    {
        return Ok(OpenedResponse {
            status,
            kind: ResponseKind::UpgradeRequired,
            headers: response.headers.clone(),
            body: response.body.clone(),
            events: Vec::new(),
        });
    }
    if status == 409 && is_session_unknown_body(&response.body) {
        return Ok(OpenedResponse {
            status,
            kind: ResponseKind::SessionUnknown,
            headers: response.headers.clone(),
            body: response.body.clone(),
            events: Vec::new(),
        });
    }
    if !is_ok_status(status) || is_bodyless_status(status) {
        return Ok(OpenedResponse {
            status,
            kind: ResponseKind::Plain,
            headers: response.headers.clone(),
            body: response.body.clone(),
            events: Vec::new(),
        });
    }
    if response.body.is_empty() {
        return Ok(OpenedResponse {
            status,
            kind: ResponseKind::Plain,
            headers: response.headers.clone(),
            body: Vec::new(),
            events: Vec::new(),
        });
    }
    Err(CoreError::UnsealedResponse)
}

fn filtered_json_headers(headers: &[HttpHeader]) -> Vec<HttpHeader> {
    let mut filtered: Vec<HttpHeader> = headers
        .iter()
        .filter(|header| {
            !header.name.eq_ignore_ascii_case("content-length")
                && !header.name.eq_ignore_ascii_case("content-type")
        })
        .cloned()
        .collect();
    filtered.push(HttpHeader {
        name: "content-type".to_string(),
        value: E2EE_CONTENT_TYPE_PLAIN.to_string(),
    });
    filtered
}

fn filtered_stream_headers(headers: &[HttpHeader]) -> Vec<HttpHeader> {
    headers
        .iter()
        .filter(|header| !header.name.eq_ignore_ascii_case("content-length"))
        .cloned()
        .collect()
}
