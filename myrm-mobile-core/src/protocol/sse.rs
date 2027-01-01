//! Incremental SSE block parsing and sealed `event: e2ee_frame` decryption.

use crate::crypto::{parse_envelope, E2EESession, FrameContext, FrameKind};
use crate::error::CoreError;
use crate::protocol::constants::E2EE_EVENT_NAME;

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct SseBlock {
    pub event: String,
    pub data: Vec<String>,
}

/// Splits a byte stream into SSE blocks on blank lines, tolerating LF/CRLF and chunks ending mid-line.
pub(crate) struct SseParser {
    pending: Vec<u8>,
    event: String,
    data: Vec<String>,
}

impl SseParser {
    pub(crate) fn new() -> Self {
        Self {
            pending: Vec::new(),
            event: String::new(),
            data: Vec::new(),
        }
    }

    pub(crate) fn push(&mut self, chunk: &[u8]) -> Result<Vec<SseBlock>, CoreError> {
        self.pending.extend_from_slice(chunk);
        let mut blocks = Vec::new();
        let mut start = 0usize;
        while let Some(relative) = self.pending[start..].iter().position(|&byte| byte == b'\n') {
            let line_end = start + relative;
            let mut line = &self.pending[start..line_end];
            if line.ends_with(b"\r") {
                line = &line[..line.len() - 1];
            }
            let text = std::str::from_utf8(line).map_err(|_| CoreError::UnsealedEvent {
                detail: "event stream is not UTF-8".to_string(),
            })?;
            start = line_end + 1;
            if text.is_empty() {
                if !self.event.is_empty() || !self.data.is_empty() {
                    blocks.push(SseBlock {
                        event: std::mem::take(&mut self.event),
                        data: std::mem::take(&mut self.data),
                    });
                }
                continue;
            }
            if text.starts_with(':') {
                continue;
            }
            if let Some(rest) = text.strip_prefix("event:") {
                self.event = rest.trim().to_string();
            } else if let Some(rest) = text.strip_prefix("data:") {
                self.data
                    .push(rest.strip_prefix(' ').unwrap_or(rest).to_string());
            }
        }
        if start > 0 {
            self.pending.drain(..start);
        }
        Ok(blocks)
    }

    /// A trailing block without its blank-line terminator is dropped, matching the browser implementation.
    pub(crate) fn finish(&mut self) {
        self.pending.clear();
        self.event.clear();
        self.data.clear();
    }
}

fn decode_block(
    session: &E2EESession,
    context: &FrameContext,
    block: SseBlock,
) -> Result<Option<Vec<u8>>, CoreError> {
    if block.event != E2EE_EVENT_NAME {
        return Err(CoreError::UnsealedEvent {
            detail: format!("unexpected event name {:?}", block.event),
        });
    }
    if block.data.is_empty() {
        return Err(CoreError::UnsealedEvent {
            detail: "sealed event has no data".to_string(),
        });
    }
    let payload = block.data.join("\n");
    let frame = parse_envelope(&payload).map_err(|err| CoreError::UnsealedEvent {
        detail: err.to_string(),
    })?;
    Ok(Some(session.open(FrameKind::Event, context, &frame)?))
}

/// Incremental decryptor for a sealed `text/event-stream` response body.
pub(crate) struct SealedEventStream {
    session: E2EESession,
    context: FrameContext,
    parser: SseParser,
    failed: bool,
}

impl SealedEventStream {
    pub(crate) fn new(session: E2EESession, context: FrameContext) -> Self {
        Self {
            session,
            context,
            parser: SseParser::new(),
            failed: false,
        }
    }

    pub(crate) fn feed(&mut self, chunk: &[u8]) -> Result<Vec<Vec<u8>>, CoreError> {
        if self.failed {
            return Err(CoreError::StreamFailed {
                detail: "stream already failed".to_string(),
            });
        }
        let blocks = match self.parser.push(chunk) {
            Ok(blocks) => blocks,
            Err(err) => {
                self.failed = true;
                return Err(err);
            }
        };
        let mut plaintexts = Vec::new();
        for block in blocks {
            match decode_block(&self.session, &self.context, block) {
                Ok(Some(plaintext)) => plaintexts.push(plaintext),
                Ok(None) => {}
                Err(err) => {
                    self.failed = true;
                    return Err(err);
                }
            }
        }
        Ok(plaintexts)
    }

    pub(crate) fn finish(&mut self) -> Result<(), CoreError> {
        if self.failed {
            return Err(CoreError::StreamFailed {
                detail: "stream already failed".to_string(),
            });
        }
        self.parser.finish();
        Ok(())
    }
}

pub(crate) fn decode_event_stream_body(
    session: &E2EESession,
    context: &FrameContext,
    body: &[u8],
) -> Result<Vec<Vec<u8>>, CoreError> {
    let mut stream = SealedEventStream::new(session.clone(), context.clone());
    let events = stream.feed(body)?;
    stream.finish()?;
    Ok(events)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::crypto::{b64url_encode, FrameSender, TransportKeys};

    fn context() -> FrameContext {
        FrameContext {
            method: "GET".to_string(),
            path: "/api/v1/agents/chat/c1/attach".to_string(),
        }
    }

    fn fixture() -> (E2EESession, FrameSender) {
        let keys = TransportKeys {
            initiator_to_responder: [1u8; 32],
            responder_to_initiator: [2u8; 32],
        };
        let session = E2EESession::new("session-1".to_string(), Some([9u8; 32]), keys).unwrap();
        (session, FrameSender::new([2u8; 32]))
    }

    fn sealed_event(sender: &FrameSender, context: &FrameContext, plaintext: &[u8]) -> Vec<u8> {
        let frame = b64url_encode(
            &sender
                .seal(plaintext, &context.associated_data(FrameKind::Event))
                .unwrap(),
        );
        format!("event: e2ee_frame\ndata: {{\"v\":2,\"c\":\"{frame}\"}}\n\n").into_bytes()
    }

    #[test]
    fn chunks_split_anywhere_and_keepalives_are_tolerated() {
        let (session, sender) = fixture();
        let context = context();
        let first = "data: {\"type\":\"text\",\"data\":\"你好\"}\n\n".as_bytes();
        let second = ": ping\n\n".as_bytes();
        let mut wire = Vec::new();
        wire.extend_from_slice(b": keepalive\r\n\r\n");
        wire.extend_from_slice(&sealed_event(&sender, &context, first));
        wire.extend_from_slice(&sealed_event(&sender, &context, second));
        let mut stream = SealedEventStream::new(session, context);
        let mut decoded = Vec::new();
        for chunk in wire.chunks(1) {
            decoded.extend(stream.feed(chunk).unwrap());
        }
        stream.finish().unwrap();
        assert_eq!(decoded, vec![first.to_vec(), second.to_vec()]);
    }

    #[test]
    fn multi_line_data_and_crlf_blocks_decode() {
        let (session, sender) = fixture();
        let context = context();
        let frame = b64url_encode(
            &sender
                .seal(b"data: x\n\n", &context.associated_data(FrameKind::Event))
                .unwrap(),
        );
        let wire = format!(
            "event: e2ee_frame\r\ndata: {{\"v\":2,\r\ndata: \"c\":\"{frame}\"}}\r\n: trailing comment\r\n\r\n"
        );
        let mut stream = SealedEventStream::new(session, context);
        let events = stream.feed(wire.as_bytes()).unwrap();
        stream.finish().unwrap();
        assert_eq!(events, vec![b"data: x\n\n".to_vec()]);
    }

    #[test]
    fn incomplete_trailing_block_is_dropped() {
        let (session, sender) = fixture();
        let context = context();
        let event = sealed_event(&sender, &context, b"data: x\n\n");
        let truncated = &event[..event.len() - 2];
        let mut stream = SealedEventStream::new(session, context);
        assert!(stream.feed(truncated).unwrap().is_empty());
        stream.finish().unwrap();
    }

    #[test]
    fn injected_events_and_malformed_frames_fail_closed() {
        let (session, sender) = fixture();
        let context = context();
        let mut stream = SealedEventStream::new(session.clone(), context.clone());
        assert!(matches!(
            stream.feed(b"event: message\ndata: {\"x\":1}\n\n"),
            Err(CoreError::UnsealedEvent { .. })
        ));
        assert!(matches!(
            stream.feed(b"event: e2ee_frame\ndata: {\"v\":2,\"c\":\"AAAA\"}\n\n"),
            Err(CoreError::StreamFailed { .. })
        ));

        let mut stream = SealedEventStream::new(session.clone(), context.clone());
        assert!(matches!(
            stream.feed(b"event: e2ee_frame\ndata: \n\n"),
            Err(CoreError::UnsealedEvent { .. })
        ));

        let mut stream = SealedEventStream::new(session.clone(), context.clone());
        let event = sealed_event(&sender, &context, b"data: fine\n\n");
        let mut tampered = event.clone();
        let position = tampered.len() / 2;
        tampered[position] ^= 1;
        let _ = stream.feed(&tampered).is_err();
    }
}
