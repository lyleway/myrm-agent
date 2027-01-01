//! Relay `/d/` guard normalization and across-FFI single-flight handshake leadership.

mod common;

use std::sync::{mpsc, Arc, Barrier};

use common::MemoryCredentialStore;
use myrm_mobile_core::crypto::generate_keypair;
use myrm_mobile_core::pairing::MobileChannel;
use myrm_mobile_core::{encode_desktop_public_key, CoreError, HostProfile, MobileClient};

const DEVICE: &str = "abcdefghijklmnopqrstuv";

fn relay_profile() -> HostProfile {
    HostProfile {
        profile_id: "relay-guard".into(),
        base_url: "https://relay.example".into(),
        channel: MobileChannel::SelfHostedRelay,
        relay_device_id: Some(DEVICE.into()),
        registered_projects: vec![],
    }
}

#[test]
fn relay_guard_rejects_normalized_and_percent_decoded_d_paths() {
    let store = MemoryCredentialStore::new();
    let client = MobileClient::new(relay_profile(), Box::new(store)).unwrap();
    let targets = [
        format!("/d/{DEVICE}/mobile"),
        "/d".to_string(),
        format!("/./d/{DEVICE}/mobile"),
        format!("/x/../d/{DEVICE}/mobile"),
        format!("/%64/{DEVICE}/mobile"),
        format!("/%44/{DEVICE}/mobile"),
        format!("/%64%2F{DEVICE}%2Fmobile"),
    ];
    for target in targets {
        assert!(
            matches!(
                client.prepare_request("GET".to_string(), target.clone(), None, vec![]),
                Err(CoreError::InvalidRequest { .. })
            ),
            "relay API target {target:?} must be refused after normalization"
        );
    }
    assert!(matches!(
        client.prepare_request("GET".to_string(), "/mobile".to_string(), None, vec![]),
        Err(CoreError::MissingSession)
    ));
}

#[test]
fn concurrent_begin_handshake_has_exactly_one_leader_across_ffi_callers() {
    let store = MemoryCredentialStore::new();
    let profile = HostProfile {
        profile_id: "leader".into(),
        base_url: "http://192.168.1.2:8080".into(),
        channel: MobileChannel::Lan,
        relay_device_id: None,
        registered_projects: vec![],
    };
    let client = MobileClient::new(profile, Box::new(store)).unwrap();
    let (public, _) = generate_keypair().unwrap();
    let key = encode_desktop_public_key(&public).unwrap();
    client
        .adopt_pairing_link(format!("http://192.168.1.2:8080/mobile#e2ee={key}"))
        .unwrap();
    let workers = 8usize;
    let barrier = Arc::new(Barrier::new(workers));
    let (sender, receiver) = mpsc::channel();
    let mut handles = Vec::with_capacity(workers);
    for _ in 0..workers {
        let client = Arc::clone(&client);
        let barrier = Arc::clone(&barrier);
        let sender = sender.clone();
        handles.push(std::thread::spawn(move || {
            barrier.wait();
            let ticket = client.begin_handshake().unwrap();
            assert_eq!(ticket.attempt().attempt_id(), ticket.attempt_id());
            assert_eq!(ticket.attempt().request().unwrap().method, "POST");
            sender.send(ticket).unwrap();
        }));
    }
    let mut tickets = Vec::with_capacity(workers);
    for _ in 0..workers {
        tickets.push(receiver.recv().unwrap());
    }
    for handle in handles {
        handle.join().unwrap();
    }
    assert_eq!(
        tickets.iter().filter(|ticket| ticket.is_leader()).count(),
        1
    );
    let attempt_id = tickets[0].attempt_id();
    assert!(attempt_id > 0);
    assert!(tickets
        .iter()
        .all(|ticket| ticket.attempt_id() == attempt_id));
    let first_attempt = tickets[0].attempt();
    assert!(tickets
        .iter()
        .all(|ticket| Arc::ptr_eq(&first_attempt, &ticket.attempt())));
}
