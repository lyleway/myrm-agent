//! Core state shared by the UniFFI objects: profile, credentials, session slots and single-flight handshakes.

use std::sync::{Arc, Mutex, MutexGuard, Weak};

use crate::client::dto::SessionStateDto;
use crate::client::objects::{HandshakeAttempt, PreparedRequest};
use crate::crypto::{b64url_decode, b64url_encode, E2EESession, Handshake};
use crate::error::{internal, CoreError};
use crate::pairing::credentials::{
    credential_key, CredentialStore, KEY_DESKTOP_PUBLIC_KEY, KEY_PAIR_TOKEN,
};
use crate::pairing::link::{parse_pair_token_claims_str, parse_pairing_link_str};
use crate::pairing::profile::{HostProfile, MobileChannel, NormalizedProfile};
use crate::pairing::relay_landing::{validate_relay_landing, RoutingCookieJar};
use crate::pairing::{PairTokenClaimsDto, PairingLinkInfo, RelayLandingResult};
use crate::protocol::constants::{E2EE_HANDSHAKE_PATH, E2EE_PROLOGUE};
use crate::protocol::handshake::build_hello_request;
use crate::protocol::http::{HttpHeader, HttpResponse};
use crate::protocol::request::{build_sealed_request, SealedRequestInput, TargetOrigin};

pub(crate) fn lock<T>(mutex: &Mutex<T>) -> Result<MutexGuard<'_, T>, CoreError> {
    mutex.lock().map_err(|_| internal("mutex poisoned"))
}

pub(crate) struct SessionSlot {
    pub session: E2EESession,
    pub generation: u64,
    pub server_key: [u8; 32],
}

struct PendingHandshake {
    id: u64,
    weak: Weak<HandshakeAttempt>,
}

pub(crate) struct ClientState {
    pub desktop_public_key: Option<[u8; 32]>,
    pub pair_token: Option<String>,
    pub session: Option<SessionSlot>,
    pub generation: u64,
    attempt_counter: u64,
    pending_handshake: Option<PendingHandshake>,
}

pub(crate) struct ClientCore {
    pub profile: NormalizedProfile,
    credentials: Box<dyn CredentialStore>,
    pub state: Mutex<ClientState>,
    pub cookies: Mutex<RoutingCookieJar>,
}

impl ClientCore {
    pub(crate) fn new(
        profile: HostProfile,
        credentials: Box<dyn CredentialStore>,
    ) -> Result<Arc<Self>, CoreError> {
        let normalized = NormalizedProfile::validate(profile)?;
        let desktop_key = credentials
            .load(credential_key(
                &normalized.profile_id,
                KEY_DESKTOP_PUBLIC_KEY,
            ))
            .and_then(|encoded| decode_desktop_key(&encoded));
        let pair_token = credentials
            .load(credential_key(&normalized.profile_id, KEY_PAIR_TOKEN))
            .filter(|value| !value.is_empty());
        let cookies = RoutingCookieJar::seeded_for(&normalized);
        Ok(Arc::new(Self {
            profile: normalized,
            credentials,
            state: Mutex::new(ClientState {
                desktop_public_key: desktop_key,
                pair_token,
                session: None,
                generation: 0,
                attempt_counter: 0,
                pending_handshake: None,
            }),
            cookies: Mutex::new(cookies),
        }))
    }

    pub(crate) fn profile_snapshot(&self) -> HostProfile {
        self.profile.profile()
    }

    pub(crate) fn adopt_pairing_link(&self, link: &str) -> Result<PairingLinkInfo, CoreError> {
        let info = parse_pairing_link_str(link)?;
        if info.origin != self.profile.origin_text
            || info.channel != self.profile.channel
            || info.relay_device_id != self.profile.relay_device_id
        {
            return Err(CoreError::InvalidPairingLink {
                detail: "link does not match this host profile".to_string(),
            });
        }
        let desktop_key = match info.desktop_public_key_b64.as_deref() {
            Some(raw) => {
                let decoded = b64url_decode(raw).map_err(|_| CoreError::InvalidPairingLink {
                    detail: "desktop public key is not valid base64".to_string(),
                })?;
                Some(<[u8; 32]>::try_from(decoded.as_slice()).map_err(|_| {
                    CoreError::InvalidPairingLink {
                        detail: "desktop public key must be 32 bytes".to_string(),
                    }
                })?)
            }
            None => None,
        };
        let token_update = info.pair_token.clone();
        {
            let mut state = lock(&self.state)?;
            if let Some(key) = desktop_key {
                let key_changed = state.desktop_public_key != Some(key)
                    || state
                        .session
                        .as_ref()
                        .is_some_and(|slot| slot.server_key != key);
                if key_changed {
                    state.session = None;
                    state.pending_handshake = None;
                }
                state.desktop_public_key = Some(key);
            }
            if let Some(token) = &token_update {
                state.pair_token = Some(token.clone());
            }
        }
        if let Some(key) = desktop_key {
            self.credentials.save(
                credential_key(&self.profile.profile_id, KEY_DESKTOP_PUBLIC_KEY),
                b64url_encode(&key),
            );
        }
        if let Some(token) = token_update {
            self.credentials.save(
                credential_key(&self.profile.profile_id, KEY_PAIR_TOKEN),
                token,
            );
        }
        Ok(info)
    }

    pub(crate) fn store_pair_token(&self, token: Option<String>) {
        let normalized = token.filter(|value| !value.is_empty());
        if let Ok(mut state) = self.state.lock() {
            state.pair_token = normalized.clone();
        }
        let key = credential_key(&self.profile.profile_id, KEY_PAIR_TOKEN);
        match normalized {
            Some(token) => self.credentials.save(key, token),
            None => self.credentials.delete(key),
        }
    }

    pub(crate) fn pair_token_claims(&self) -> Option<PairTokenClaimsDto> {
        let state = self.state.lock().ok()?;
        state
            .pair_token
            .as_deref()
            .and_then(parse_pair_token_claims_str)
    }

    pub(crate) fn session_state(&self) -> Result<SessionStateDto, CoreError> {
        let state = lock(&self.state)?;
        Ok(state_dto(&state))
    }

    pub(crate) fn begin_handshake(self: &Arc<Self>) -> Result<Arc<HandshakeAttempt>, CoreError> {
        let mut state = lock(&self.state)?;
        if let Some(pending) = &state.pending_handshake {
            if let Some(existing) = pending.weak.upgrade() {
                if existing.is_open()? {
                    return Ok(existing);
                }
            }
        }
        let desktop_key = state
            .desktop_public_key
            .ok_or(CoreError::MissingDesktopKey)?;
        let mut handshake = Handshake::initiator(E2EE_PROLOGUE, &desktop_key, None)?;
        let hello = handshake.write_message(&[])?;
        let cookie = lock(&self.cookies)?.header_for(&self.profile.host, &self.profile.scheme);
        let request = build_hello_request(
            &self.profile.origin_text,
            E2EE_HANDSHAKE_PATH,
            cookie.as_deref(),
            &hello,
        )?;
        state.attempt_counter = state.attempt_counter.saturating_add(1);
        let attempt_id = state.attempt_counter;
        let attempt = Arc::new(HandshakeAttempt::new(
            self.clone(),
            attempt_id,
            desktop_key,
            handshake,
            request,
        ));
        state.pending_handshake = Some(PendingHandshake {
            id: attempt_id,
            weak: Arc::downgrade(&attempt),
        });
        Ok(attempt)
    }

    pub(crate) fn finish_pending(&self, attempt_id: u64) {
        if let Ok(mut state) = self.state.lock() {
            if state
                .pending_handshake
                .as_ref()
                .is_some_and(|pending| pending.id == attempt_id)
            {
                state.pending_handshake = None;
            }
        }
    }

    pub(crate) fn install_session(
        &self,
        attempt_id: u64,
        expected_key: &[u8; 32],
        session: E2EESession,
    ) -> Result<SessionStateDto, CoreError> {
        let mut state = lock(&self.state)?;
        if state.desktop_public_key != Some(*expected_key) {
            if state
                .pending_handshake
                .as_ref()
                .is_some_and(|pending| pending.id == attempt_id)
            {
                state.pending_handshake = None;
            }
            return Err(CoreError::InvalidHandshake {
                detail: "the desktop public key changed during the handshake".to_string(),
            });
        }
        if state
            .pending_handshake
            .as_ref()
            .is_some_and(|pending| pending.id == attempt_id)
        {
            state.pending_handshake = None;
        }
        state.generation = state.generation.saturating_add(1);
        let generation = state.generation;
        let server_key = *expected_key;
        state.session = Some(SessionSlot {
            session,
            generation,
            server_key,
        });
        Ok(state_dto(&state))
    }

    pub(crate) fn prepare_request(
        self: &Arc<Self>,
        method: String,
        target: String,
        body: Option<Vec<u8>>,
        extra_headers: Vec<HttpHeader>,
    ) -> Result<Arc<PreparedRequest>, CoreError> {
        let raw_path = target.split('?').next().unwrap_or(target.as_str());
        if self.profile.channel == MobileChannel::SelfHostedRelay
            && (raw_path == "/d" || raw_path.starts_with("/d/"))
        {
            return Err(CoreError::InvalidRequest {
                detail: "relay landing paths carry /d/<device>; sealed requests must use the unprefixed target path"
                    .to_string(),
            });
        }
        let (session, generation, pair_token) = {
            let state = lock(&self.state)?;
            let Some(slot) = &state.session else {
                return Err(CoreError::MissingSession);
            };
            (
                slot.session.clone(),
                slot.generation,
                state.pair_token.clone(),
            )
        };
        let cookie = lock(&self.cookies)?.header_for(&self.profile.host, &self.profile.scheme);
        let plan = build_sealed_request(
            TargetOrigin {
                url: &self.profile.origin,
                text: &self.profile.origin_text,
            },
            SealedRequestInput {
                session: &session,
                pair_token: pair_token.as_deref(),
                method: &method,
                target: &target,
                body,
                extra_headers: &extra_headers,
                cookie_header: cookie.as_deref(),
            },
        )?;
        Ok(Arc::new(PreparedRequest::new(
            self.clone(),
            plan,
            session,
            generation,
            false,
        )))
    }

    pub(crate) fn prepare_retry(
        self: &Arc<Self>,
        prepared: &Arc<PreparedRequest>,
    ) -> Result<Arc<PreparedRequest>, CoreError> {
        let mut inner = lock(&prepared.inner)?;
        if inner.recovery_used {
            return Err(CoreError::RetryAlreadyUsed);
        }
        if !inner.session_unknown_seen {
            return Err(CoreError::RetryNotAllowed {
                detail: "only an exact 409 e2ee_session_unknown may be recovered".to_string(),
            });
        }
        let prepared_generation = inner.session_generation;
        let method = inner.plan.method.clone();
        let target = inner.plan.target.clone();
        let body = inner.plan.plaintext_body.clone();
        let extra_headers = inner.plan.extra_headers.clone();
        let (session, generation, pair_token) = {
            let state = lock(&self.state)?;
            let Some(slot) = &state.session else {
                return Err(CoreError::MissingSession);
            };
            (
                slot.session.clone(),
                slot.generation,
                state.pair_token.clone(),
            )
        };
        if generation == prepared_generation {
            return Err(CoreError::RetryNotAllowed {
                detail: "session has not been re-established with a new handshake".to_string(),
            });
        }
        let cookie = lock(&self.cookies)?.header_for(&self.profile.host, &self.profile.scheme);
        let plan = build_sealed_request(
            TargetOrigin {
                url: &self.profile.origin,
                text: &self.profile.origin_text,
            },
            SealedRequestInput {
                session: &session,
                pair_token: pair_token.as_deref(),
                method: &method,
                target: &target,
                body,
                extra_headers: &extra_headers,
                cookie_header: cookie.as_deref(),
            },
        )?;
        inner.recovery_used = true;
        Ok(Arc::new(PreparedRequest::new(
            self.clone(),
            plan,
            session,
            generation,
            true,
        )))
    }

    pub(crate) fn validate_relay_landing(
        &self,
        response: &HttpResponse,
    ) -> Result<RelayLandingResult, CoreError> {
        let (result, cookie) = validate_relay_landing(&self.profile, response)?;
        lock(&self.cookies)?.set(cookie);
        Ok(result)
    }
}

fn decode_desktop_key(encoded: &str) -> Option<[u8; 32]> {
    let decoded = b64url_decode(encoded).ok()?;
    <[u8; 32]>::try_from(decoded.as_slice()).ok()
}

fn state_dto(state: &ClientState) -> SessionStateDto {
    let server_key = state
        .session
        .as_ref()
        .map(|slot| slot.server_key)
        .or(state.desktop_public_key);
    SessionStateDto {
        established: state.session.is_some(),
        generation: state.generation,
        session_id_prefix: state
            .session
            .as_ref()
            .map(|slot| slot.session.session_id().chars().take(8).collect()),
        server_public_key_b64: server_key.map(|key| b64url_encode(&key)),
    }
}
