//! Sealed request preparation and single-recovery re-sealing (safe reads only).

use std::sync::Arc;

use crate::client::core::{lock, ClientCore};
use crate::client::objects::PreparedRequest;
use crate::error::CoreError;
use crate::pairing::profile::MobileChannel;
use crate::protocol::constants::is_safe_read_method;
use crate::protocol::http::HttpHeader;
use crate::protocol::request::{
    build_sealed_request, build_target, SealedRequestInput, TargetOrigin,
};

pub(crate) fn prepare_request(
    core: &Arc<ClientCore>,
    method: String,
    target: String,
    body: Option<Vec<u8>>,
    extra_headers: Vec<HttpHeader>,
) -> Result<Arc<PreparedRequest>, CoreError> {
    // Normalize and percent-decode the target before consuming any FrameSender counter or applying the relay guard.
    let (_, decoded_path) = build_target(&core.profile.origin, &core.profile.origin_text, &target)?;
    if core.profile.channel == MobileChannel::SelfHostedRelay
        && is_relay_landing_prefix(&decoded_path)
    {
        return Err(CoreError::InvalidRequest {
            detail: "relay landing paths carry /d/<device>; sealed requests must use the unprefixed target path"
                .to_string(),
        });
    }
    let (session, generation, pair_token) = {
        let state = lock(&core.state)?;
        let Some(slot) = &state.session else {
            return Err(CoreError::MissingSession);
        };
        (
            slot.session.clone(),
            slot.generation,
            state.pair_token.clone(),
        )
    };
    let cookie = lock(&core.cookies)?.header_for(&core.profile.host, &core.profile.scheme);
    let plan = build_sealed_request(
        TargetOrigin {
            url: &core.profile.origin,
            text: &core.profile.origin_text,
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
        core.clone(),
        plan,
        session,
        generation,
        false,
    )))
}

pub(crate) fn ensure_same_core(
    client: &Arc<ClientCore>,
    prepared: &Arc<ClientCore>,
) -> Result<(), CoreError> {
    if Arc::ptr_eq(client, prepared) {
        Ok(())
    } else {
        Err(CoreError::InvalidRequest {
            detail: "prepared request belongs to another client".to_string(),
        })
    }
}

fn is_relay_landing_prefix(path: &str) -> bool {
    // The relay matches lowercase `/d/`; reject case variants too so proxies that case-fold cannot smuggle a sealed
    // request onto the landing redirect path.
    path.eq_ignore_ascii_case("/d")
        || (path.len() >= 3 && path.as_bytes()[..3].eq_ignore_ascii_case(b"/d/"))
}

pub(crate) fn prepare_retry(
    core: &Arc<ClientCore>,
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
    if !is_safe_read_method(&inner.plan.method) {
        return Err(CoreError::RetryNotAllowed {
            detail: "an unauthenticated 409 e2ee_session_unknown on a write is not auto-replayed; re-handshake and verify server state"
                .to_string(),
        });
    }
    let prepared_generation = inner.session_generation;
    let method = inner.plan.method.clone();
    let target = inner.plan.target.clone();
    let body = inner.plan.plaintext_body.clone();
    let extra_headers = inner.plan.extra_headers.clone();
    let (session, generation, pair_token) = {
        let state = lock(&core.state)?;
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
    let cookie = lock(&core.cookies)?.header_for(&core.profile.host, &core.profile.scheme);
    let plan = build_sealed_request(
        TargetOrigin {
            url: &core.profile.origin,
            text: &core.profile.origin_text,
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
        core.clone(),
        plan,
        session,
        generation,
        true,
    )))
}
