//! Incremental SSE block parsing and sealed `event: e2ee_frame` decryption.

use crate::crypto::{parse_envelope, E2EESession, FrameContext, FrameKind};
use crate::error::CoreError;
use crate::protocol::constants::E2EE_EVENT_NAME;

/// Per-event/line buffer cap aligned with the relay's 16 MiB upper bound; iOS extensions can be killed far below
/// unbounded growth, so a peer feeding bytes without a delimiter fails closed instead of exhausting memory.
pub(crate) const MAX_SSE_BLOCK_BYTES: usize = 16 * 1024 * 1024;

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
    data_bytes: usize,
    limit: usize,
}

impl SseParser {
    pub(crate) fn new() -> Self {
        Self::with_limit(MAX_SSE_BLOCK_BYTES)
    }

    fn with_limit(limit: usize) -> Self {
        Self {
            pending: Vec::new(),
            event: String::new(),
            data: Vec::new(),
            data_bytes: 0,
            limit,
        }
    }

    pub(crate) fn push(&mut self, chunk: &[u8]) -> Result<Vec<SseBlock>, CoreError> {
        let mut blocks = Vec::new();
        let mut offset = 0usize;
        while offset < chunk.len() {
            let remaining = &chunk[offset..];
            let newline = remaining.iter().position(|&byte| byte == b'\n');
            let segment_end = newline.unwrap_or(remaining.len());
            let segment = &remaining[..segment_end];
            let next_pending = self.pending.len().saturating_add(segment.len());
            if next_pending.saturating_add(self.data_bytes) > self.limit {
                return Err(CoreError::StreamTooLarge {
                    detail: format!("SSE block exceeds {} bytes", self.limit),
                });
            }
            self.pending.extend_from_slice(segment);
            if newline.is_none() {
                break;
            }
            let mut line = std::mem::take(&mut self.pending);
            if line.ends_with(b"\r") {
                line.pop();
            }
            let processed = self.process_line(&line, &mut blocks);
            self.pending = line;
            self.pending.clear();
            processed?;
            offset += segment_end + 1;
            debug_assert!(offset <= chunk.len());
        }
        Ok(blocks)
    }

    fn process_line(&mut self, line: &[u8], blocks: &mut Vec<SseBlock>) -> Result<(), CoreError> {
        let text = std::str::from_utf8(line).map_err(|_| CoreError::UnsealedEvent {
            detail: "event stream is not UTF-8".to_string(),
        })?;
        if text.is_empty() {
            if !self.event.is_empty() || !self.data.is_empty() {
                blocks.push(SseBlock {
                    event: std::mem::take(&mut self.event),
                    data: std::mem::take(&mut self.data),
                });
                self.data_bytes = 0;
            }
            return Ok(());
        }
        if text.starts_with(':') {
            return Ok(());
        }
        if let Some(rest) = text.strip_prefix("event:") {
            self.event = rest.trim().to_string();
        } else if let Some(rest) = text.strip_prefix("data:") {
            let value = rest.strip_prefix(' ').unwrap_or(rest);
            self.data_bytes = self.data_bytes.saturating_add(line.len());
            if self.data_bytes > self.limit {
                return Err(CoreError::StreamTooLarge {
                    detail: format!("SSE event data exceeds {} bytes", self.limit),
                });
            }
            self.data.push(value.to_string());
        }
        Ok(())
    }

    /// A trailing block without its blank-line terminator is dropped, matching the browser implementation.
    pub(crate) fn finish(&mut self) {
        self.pending.clear();
        self.event.clear();
        self.data.clear();
        self.data_bytes = 0;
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
    use crate::crypto::{b64url_decode, b64url_encode, FrameSender, TransportKeys};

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
        let (session, _) = fixture();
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

        let (session, sender) = fixture();
        let frame = sender
            .seal(
                b"data: fine\n\n",
                &context.associated_data(FrameKind::Event),
            )
            .unwrap();
        let mut tampered_frame = frame.clone();
        let last = tampered_frame.len() - 1;
        tampered_frame[last] ^= 1;
        let tampered = format!(
            "event: e2ee_frame\ndata: {{\"v\":2,\"c\":\"{}\"}}\n\n",
            b64url_encode(&tampered_frame)
        );
        let mut stream = SealedEventStream::new(session, context);
        assert!(matches!(
            stream.feed(tampered.as_bytes()),
            Err(CoreError::DecryptionFailed)
        ));
        assert!(matches!(
            stream.feed(b": keepalive\n\n"),
            Err(CoreError::StreamFailed { .. })
        ));
        assert_eq!(b64url_decode(&b64url_encode(&frame)).unwrap(), frame);
    }

    #[test]
    fn oversized_buffers_fail_closed_at_the_bound() {
        assert_eq!(MAX_SSE_BLOCK_BYTES, 16 * 1024 * 1024);
        let mut parser = SseParser::with_limit(32);
        assert!(matches!(
            parser.push(&[b'a'; 33]),
            Err(CoreError::StreamTooLarge { .. })
        ));
        let mut parser = SseParser::with_limit(32);
        assert!(parser.push(b"event: e2ee_frame\n").unwrap().is_empty());
        assert!(parser.push(b"data: 1234567890\n").unwrap().is_empty());
        assert!(matches!(
            parser.push(b"data: 12345678901234567\n"),
            Err(CoreError::StreamTooLarge { .. })
        ));
        let mut parser = SseParser::with_limit(64);
        let block = parser
            .push(b"event: e2ee_frame\ndata: ok\n\n")
            .expect("small block parses");
        assert_eq!(block.len(), 1);
        assert_eq!(block[0].event, "e2ee_frame");
        assert_eq!(block[0].data, vec!["ok"]);
        let mut parser = SseParser::with_limit(32);
        assert!(matches!(
            parser.push(b"data:\ndata:\ndata:\ndata:\ndata:\ndata:\ndata:\n"),
            Err(CoreError::StreamTooLarge { .. })
        ));
    }
}
