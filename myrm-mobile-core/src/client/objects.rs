//! UniFFI objects: MobileClient, HandshakeAttempt, PreparedRequest and EventStreamDecoder.

use std::sync::{Arc, Mutex};

use crate::client::core::{lock, ClientCore};
use crate::client::dto::SessionStateDto;
use crate::client::requests::ensure_same_core;
use crate::crypto::{E2EESession, FrameContext, Handshake};
use crate::error::CoreError;
use crate::pairing::credentials::CredentialStore;
use crate::pairing::profile::{HostProfile, RegisteredProject};
use crate::pairing::{PairTokenClaimsDto, PairingLinkInfo, RelayLandingResult};
use crate::protocol::constants::is_ok_status;
use crate::protocol::handshake::complete_handshake;
use crate::protocol::http::{media_type, HttpHeader, HttpRequestSpec, HttpResponse};
use crate::protocol::request::SealedRequestPlan;
use crate::protocol::response::{open_sealed_response, DecodedEvent, OpenedResponse, ResponseKind};
use crate::protocol::sse::SealedEventStream;

pub(crate) struct AttemptState {
    handshake: Option<Handshake>,
    desktop_key: [u8; 32],
    request: HttpRequestSpec,
    consumed: bool,
}

/// One in-flight Noise handshake. `complete` consumes it exactly once.
#[derive(uniffi::Object)]
pub struct HandshakeAttempt {
    core: Arc<ClientCore>,
    attempt_id: u64,
    state: Mutex<AttemptState>,
}

impl HandshakeAttempt {
    pub(crate) fn new(
        core: Arc<ClientCore>,
        attempt_id: u64,
        desktop_key: [u8; 32],
        handshake: Handshake,
        request: HttpRequestSpec,
    ) -> Self {
        Self {
            core,
            attempt_id,
            state: Mutex::new(AttemptState {
                handshake: Some(handshake),
                desktop_key,
                request,
                consumed: false,
            }),
        }
    }

    pub(crate) fn is_open(&self) -> Result<bool, CoreError> {
        Ok(!lock(&self.state)?.consumed)
    }
}

#[uniffi::export]
impl HandshakeAttempt {
    /// Stable id of the single-flight attempt; repeated `begin_handshake` calls reuse this id.
    pub fn attempt_id(&self) -> u64 {
        self.attempt_id
    }

    pub fn request(&self) -> Result<HttpRequestSpec, CoreError> {
        Ok(lock(&self.state)?.request.clone())
    }

    pub fn complete(&self, response: HttpResponse) -> Result<SessionStateDto, CoreError> {
        let (mut handshake, desktop_key) = {
            let mut state = lock(&self.state)?;
            if state.consumed || state.handshake.is_none() {
                return Err(CoreError::HandshakeAlreadyConsumed);
            }
            state.consumed = true;
            (
                state.handshake.take().expect("checked above"),
                state.desktop_key,
            )
        };
        match complete_handshake(&mut handshake, &desktop_key, &response) {
            Ok(session) => match self
                .core
                .install_session(self.attempt_id, &desktop_key, session)
            {
                Ok(state) => Ok(state),
                Err(err) => {
                    self.core.finish_pending(self.attempt_id);
                    Err(err)
                }
            },
            Err(err) => {
                self.core.finish_pending(self.attempt_id);
                Err(err)
            }
        }
    }
}

/// Result of `begin_handshake`: only the caller whose `is_leader` is true should send the hello request and complete
/// the attempt. Concurrent callers get the same attempt id and a non-leader ticket to join the leader's task.
#[derive(uniffi::Object)]
pub struct HandshakeTicket {
    attempt: Arc<HandshakeAttempt>,
    attempt_id: u64,
    is_leader: bool,
}

impl HandshakeTicket {
    pub(crate) fn new(attempt: Arc<HandshakeAttempt>, attempt_id: u64, is_leader: bool) -> Self {
        Self {
            attempt,
            attempt_id,
            is_leader,
        }
    }
}

#[uniffi::export]
impl HandshakeTicket {
    pub fn attempt(&self) -> Arc<HandshakeAttempt> {
        self.attempt.clone()
    }

    pub fn attempt_id(&self) -> u64 {
        self.attempt_id
    }

    pub fn is_leader(&self) -> bool {
        self.is_leader
    }
}

pub(crate) struct PreparedInner {
    pub plan: SealedRequestPlan,
    pub session: E2EESession,
    pub session_generation: u64,
    pub opened: bool,
    pub session_unknown_seen: bool,
    pub recovery_used: bool,
}

/// One sealed HTTP request. A response may be opened once; `prepare_retry` seals a fresh request after an exact
/// `e2ee_session_unknown` 409 and a new handshake, at most once per logical operation, and only for safe reads.
#[derive(uniffi::Object)]
pub struct PreparedRequest {
    pub(crate) core: Arc<ClientCore>,
    pub(crate) inner: Mutex<PreparedInner>,
}

impl PreparedRequest {
    pub(crate) fn new(
        core: Arc<ClientCore>,
        plan: SealedRequestPlan,
        session: E2EESession,
        session_generation: u64,
        recovery_used: bool,
    ) -> Self {
        Self {
            core,
            inner: Mutex::new(PreparedInner {
                plan,
                session,
                session_generation,
                opened: false,
                session_unknown_seen: false,
                recovery_used,
            }),
        }
    }
}

#[uniffi::export]
impl PreparedRequest {
    pub fn request(&self) -> Result<HttpRequestSpec, CoreError> {
        Ok(lock(&self.inner)?.plan.request.clone())
    }

    pub fn method(&self) -> Result<String, CoreError> {
        Ok(lock(&self.inner)?.plan.method.clone())
    }

    pub fn path(&self) -> Result<String, CoreError> {
        Ok(lock(&self.inner)?.plan.context.path.clone())
    }

    pub fn is_safe_read(&self) -> Result<bool, CoreError> {
        let method = lock(&self.inner)?.plan.method.clone();
        Ok(crate::protocol::constants::is_safe_read_method(&method))
    }

    pub fn is_session_recovery_attempt(&self) -> Result<bool, CoreError> {
        Ok(lock(&self.inner)?.recovery_used)
    }
}

struct DecoderState {
    stream: SealedEventStream,
    finished: bool,
}

/// Incremental decryptor for a sealed `text/event-stream` response body.
#[derive(uniffi::Object)]
pub struct EventStreamDecoder {
    state: Mutex<DecoderState>,
}

impl EventStreamDecoder {
    fn new(session: E2EESession, context: FrameContext) -> Self {
        Self {
            state: Mutex::new(DecoderState {
                stream: SealedEventStream::new(session, context),
                finished: false,
            }),
        }
    }
}

#[uniffi::export]
impl EventStreamDecoder {
    pub fn push_chunk(&self, chunk: Vec<u8>) -> Result<Vec<DecodedEvent>, CoreError> {
        let mut state = lock(&self.state)?;
        if state.finished {
            return Err(CoreError::StreamFailed {
                detail: "stream already finished".to_string(),
            });
        }
        if chunk.is_empty() {
            return Ok(Vec::new());
        }
        let plaintexts = state.stream.feed(&chunk)?;
        Ok(plaintexts
            .into_iter()
            .map(|plaintext| DecodedEvent { plaintext })
            .collect())
    }

    pub fn finish(&self) -> Result<Vec<DecodedEvent>, CoreError> {
        let mut state = lock(&self.state)?;
        if state.finished {
            return Err(CoreError::StreamFailed {
                detail: "stream already finished".to_string(),
            });
        }
        let result = state.stream.finish();
        state.finished = true;
        result.map(|_| Vec::new())
    }
}

/// The host-facing secure client for one host profile.
#[derive(uniffi::Object)]
pub struct MobileClient {
    core: Arc<ClientCore>,
}

#[uniffi::export]
impl MobileClient {
    #[uniffi::constructor]
    pub fn new(
        profile: HostProfile,
        credentials: Box<dyn CredentialStore>,
    ) -> Result<Arc<Self>, CoreError> {
        Ok(Arc::new(Self {
            core: ClientCore::new(profile, credentials)?,
        }))
    }

    pub fn profile(&self) -> HostProfile {
        self.core.profile_snapshot()
    }

    pub fn registered_projects(&self) -> Vec<RegisteredProject> {
        self.core.profile.registered_projects.clone()
    }

    pub fn adopt_pairing_link(&self, link: String) -> Result<PairingLinkInfo, CoreError> {
        self.core.adopt_pairing_link(&link)
    }

    pub fn store_pair_token(&self, token: Option<String>) {
        self.core.store_pair_token(token);
    }

    pub fn pair_token_claims(&self) -> Option<PairTokenClaimsDto> {
        self.core.pair_token_claims()
    }

    pub fn session_state(&self) -> Result<SessionStateDto, CoreError> {
        self.core.session_state()
    }

    pub fn begin_handshake(&self) -> Result<Arc<HandshakeTicket>, CoreError> {
        self.core.begin_handshake()
    }

    pub fn prepare_request(
        &self,
        method: String,
        target: String,
        body: Option<Vec<u8>>,
        extra_headers: Vec<HttpHeader>,
    ) -> Result<Arc<PreparedRequest>, CoreError> {
        self.core
            .prepare_request(method, target, body, extra_headers)
    }

    pub fn open_response(
        &self,
        prepared: &Arc<PreparedRequest>,
        response: HttpResponse,
    ) -> Result<OpenedResponse, CoreError> {
        ensure_same_core(&self.core, &prepared.core)?;
        let mut inner = lock(&prepared.inner)?;
        if inner.opened {
            return Err(CoreError::RequestAlreadyOpened);
        }
        inner.opened = true;
        let opened = open_sealed_response(
            &inner.session,
            &inner.plan.context,
            &inner.plan.method,
            &response,
        );
        if let Ok(value) = &opened {
            if value.kind == ResponseKind::SessionUnknown {
                inner.session_unknown_seen = true;
            }
        }
        opened
    }

    pub fn prepare_retry(
        &self,
        prepared: &Arc<PreparedRequest>,
    ) -> Result<Arc<PreparedRequest>, CoreError> {
        ensure_same_core(&self.core, &prepared.core)?;
        self.core.prepare_retry(prepared)
    }

    pub fn open_event_stream(
        &self,
        prepared: &Arc<PreparedRequest>,
        status: u16,
        headers: Vec<HttpHeader>,
    ) -> Result<Arc<EventStreamDecoder>, CoreError> {
        ensure_same_core(&self.core, &prepared.core)?;
        if !is_ok_status(status) || media_type(&headers).as_deref() != Some("text/event-stream") {
            return Err(CoreError::InvalidResponse {
                detail: "response is not a successful event stream".to_string(),
            });
        }
        let mut inner = lock(&prepared.inner)?;
        if inner.opened {
            return Err(CoreError::RequestAlreadyOpened);
        }
        inner.opened = true;
        let decoder = EventStreamDecoder::new(inner.session.clone(), inner.plan.context.clone());
        Ok(Arc::new(decoder))
    }

    pub fn validate_relay_landing(
        &self,
        response: HttpResponse,
    ) -> Result<RelayLandingResult, CoreError> {
        self.core.validate_relay_landing(&response)
    }

    /// Sealed POST for a one-minute voice WebSocket ticket.
    pub fn prepare_voice_ticket_request(&self) -> Result<Arc<PreparedRequest>, CoreError> {
        let path = crate::protocol::constants::VOICE_TICKET_PATH.to_string();
        self.core
            .prepare_request("POST".to_string(), path, None, vec![])
    }

    /// Sealed multipart upload with the desktop's 50 MiB per-file limit enforced.
    pub fn prepare_attachment_upload_request(
        &self,
        filename: String,
        content_type: String,
        content: Vec<u8>,
        chat_id: Option<String>,
    ) -> Result<Arc<PreparedRequest>, CoreError> {
        crate::client::attachments::prepare_attachment_upload_request(
            &self.core,
            filename,
            content_type,
            content,
            chat_id,
        )
    }
}
