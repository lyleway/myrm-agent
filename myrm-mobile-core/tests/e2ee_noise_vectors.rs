//! Official Noise NK vector plus handshake and AEAD security invariants.

use myrm_mobile_core::crypto::{
    aead_open, aead_seal, generate_keypair, Handshake, TransportKeys, COUNTER_LIMIT, KEY_BYTES,
};
use myrm_mobile_core::CoreError;
use serde_json::Value;

fn vectors() -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../shared/config/e2ee_noise_vectors.json");
    serde_json::from_str(&std::fs::read_to_string(path).expect("read e2ee vectors"))
        .expect("parse vectors")
}

fn hex(text: &str) -> Vec<u8> {
    let bytes = text.as_bytes();
    assert!(bytes.len().is_multiple_of(2));
    (0..bytes.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(&text[index..index + 2], 16).expect("hex"))
        .collect()
}

fn key32(bytes: &[u8]) -> [u8; 32] {
    <[u8; 32]>::try_from(bytes).expect("32 bytes")
}

fn official_pair(handshake: &Value) -> (Handshake, Handshake) {
    let prologue = hex(handshake["prologue"].as_str().expect("prologue"));
    let initiator = Handshake::initiator(
        &prologue,
        &hex(handshake["responder_static_public"].as_str().unwrap()),
        Some(&hex(handshake["initiator_ephemeral_secret"]
            .as_str()
            .unwrap())),
    )
    .expect("initiator");
    let responder = Handshake::responder(
        &prologue,
        &hex(handshake["responder_static_secret"].as_str().unwrap()),
        Some(&hex(handshake["responder_ephemeral_secret"]
            .as_str()
            .unwrap())),
    )
    .expect("responder");
    (initiator, responder)
}

#[test]
fn official_handshake_messages_and_hash_match_the_vector() {
    let document = vectors();
    let handshake = &document["handshake"];
    let messages = handshake["messages"].as_array().unwrap();
    let (mut initiator, mut responder) = official_pair(handshake);

    let payload0 = hex(messages[0]["payload"].as_str().unwrap());
    let first = initiator.write_message(&payload0).expect("write first");
    let first_hex: String = first.iter().map(|byte| format!("{byte:02x}")).collect();
    assert_eq!(first_hex, messages[0]["ciphertext"]);
    assert_eq!(
        responder.read_message(&first).expect("read first"),
        payload0
    );

    let payload1 = hex(messages[1]["payload"].as_str().unwrap());
    let second = responder.write_message(&payload1).expect("write second");
    let second_hex: String = second.iter().map(|byte| format!("{byte:02x}")).collect();
    assert_eq!(second_hex, messages[1]["ciphertext"]);
    assert_eq!(
        initiator.read_message(&second).expect("read second"),
        payload1
    );

    let hash_hex: String = initiator
        .handshake_hash()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    assert_eq!(hash_hex, handshake["handshake_hash"]);
    let responder_hash: String = responder
        .handshake_hash()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    assert_eq!(responder_hash, handshake["handshake_hash"]);
}

#[test]
fn official_transport_keys_and_messages_match_the_vector() {
    let document = vectors();
    let handshake = &document["handshake"];
    let transport = &document["transport"];
    let messages = handshake["messages"].as_array().unwrap();
    let (mut initiator, mut responder) = official_pair(handshake);
    let first = initiator
        .write_message(&hex(messages[0]["payload"].as_str().unwrap()))
        .unwrap();
    responder.read_message(&first).unwrap();
    let second = responder
        .write_message(&hex(messages[1]["payload"].as_str().unwrap()))
        .unwrap();
    initiator.read_message(&second).unwrap();
    let initiator_keys = initiator.split().expect("split initiator");
    let responder_keys = responder.split().expect("split responder");
    assert_eq!(initiator_keys, responder_keys);
    let initiator_hex: String = initiator_keys
        .initiator_to_responder
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let responder_hex: String = initiator_keys
        .responder_to_initiator
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    assert_eq!(initiator_hex, transport["key_initiator_to_responder"]);
    assert_eq!(responder_hex, transport["key_responder_to_initiator"]);

    let mut counters = [0u64; 2];
    for (index, message) in messages[2..].iter().enumerate() {
        let from_initiator = index % 2 == 0;
        let direction = usize::from(!from_initiator);
        let key = if from_initiator {
            initiator_keys.initiator_to_responder
        } else {
            initiator_keys.responder_to_initiator
        };
        let payload = hex(message["payload"].as_str().unwrap());
        let sealed = aead_seal(&key, counters[direction], b"", &payload).unwrap();
        let sealed_hex: String = sealed.iter().map(|b| format!("{b:02x}")).collect();
        assert_eq!(sealed_hex, message["ciphertext"]);
        assert_eq!(
            aead_open(&key, counters[direction], b"", &sealed).unwrap(),
            payload
        );
        counters[direction] += 1;
    }
}

#[test]
fn both_sides_derive_same_keys_with_fresh_ephemerals() {
    let prologue = b"myrm-remote-e2ee/2";
    for _ in 0..2 {
        let (public, secret) = generate_keypair().unwrap();
        let mut initiator = Handshake::initiator(prologue, &public, None).unwrap();
        let mut responder = Handshake::responder(prologue, &secret, None).unwrap();
        let hello = initiator.write_message(b"hello").unwrap();
        assert_eq!(responder.read_message(&hello).unwrap(), b"hello");
        let reply = responder.write_message(b"session-id").unwrap();
        assert_eq!(initiator.read_message(&reply).unwrap(), b"session-id");
        assert_eq!(initiator.handshake_hash(), responder.handshake_hash());
        assert_eq!(initiator.split().unwrap(), responder.split().unwrap());
    }
}

#[test]
fn impostor_prologue_tamper_low_order_and_lengths_are_refused() {
    let prologue = b"myrm-remote-e2ee/2";
    let (public, secret) = generate_keypair().unwrap();
    let mut initiator = Handshake::initiator(prologue, &public, None).unwrap();
    let hello = initiator.write_message(b"payload").unwrap();
    let (_, other_secret) = generate_keypair().unwrap();
    let mut impostor = Handshake::responder(prologue, &other_secret, None).unwrap();
    assert!(impostor.read_message(&hello).is_err());

    let mut wrong_prologue = Handshake::responder(b"myrm-remote-e2ee/3", &secret, None).unwrap();
    assert!(wrong_prologue.read_message(&hello).is_err());

    for position in [0usize, 31, 32, 47] {
        let mut tampered = hello.clone();
        tampered[position] ^= 1;
        let mut responder = Handshake::responder(prologue, &secret, None).unwrap();
        assert!(responder.read_message(&tampered).is_err());
    }

    let mut responder = Handshake::responder(prologue, &secret, None).unwrap();
    assert!(responder
        .read_message(&[vec![0u8; 32], vec![0u8; 16]].concat())
        .is_err());
    for length in [0usize, 47, 65_536] {
        let mut responder = Handshake::responder(prologue, &secret, None).unwrap();
        assert!(responder.read_message(&vec![0u8; length]).is_err());
    }
    let mut initiator_too_long = Handshake::initiator(prologue, &public, None).unwrap();
    assert!(initiator_too_long
        .write_message(&vec![0u8; 65_535])
        .is_err());
    assert!(Handshake::initiator(prologue, &[0u8; 31], None).is_err());
    assert!(Handshake::responder(prologue, &[0u8; 33], None).is_err());
    assert!(Handshake::initiator(prologue, &[], None).is_err());
}

#[test]
fn handshake_roles_take_turns_and_replay_gets_fresh_keys() {
    let prologue = b"myrm-remote-e2ee/2";
    let (public, secret) = generate_keypair().unwrap();
    let mut responder_before_hello = Handshake::responder(prologue, &secret, None).unwrap();
    assert!(responder_before_hello.write_message(b"").is_err());
    assert!(matches!(
        responder_before_hello.read_message(b"x"),
        Err(CoreError::InvalidHandshake { detail }) if detail.contains("poisoned")
    ));
    let mut double_writer = Handshake::initiator(prologue, &public, None).unwrap();
    assert!(double_writer.write_message(b"").is_ok());
    assert!(double_writer.write_message(b"").is_err());

    let mut initiator = Handshake::initiator(prologue, &public, None).unwrap();
    let hello = initiator.write_message(b"").unwrap();
    assert!(initiator.split().is_err());
    let mut responder = Handshake::responder(prologue, &secret, None).unwrap();
    responder.read_message(&hello).unwrap();
    assert!(responder.split().is_err());
    let reply = responder.write_message(b"").unwrap();
    initiator.read_message(&reply).unwrap();

    let mut keys = Vec::new();
    for _ in 0..2 {
        let mut replayer = Handshake::responder(prologue, &secret, None).unwrap();
        replayer.read_message(&hello).unwrap();
        replayer.write_message(b"").unwrap();
        keys.push(replayer.split().unwrap());
    }
    assert_ne!(keys[0], keys[1]);
}

#[test]
fn aead_binds_key_counter_and_associated_data() {
    let key = key32(&(0u8..32).collect::<Vec<_>>());
    let sealed = aead_seal(&key, 5, b"ad", b"plaintext").unwrap();
    assert_eq!(aead_open(&key, 5, b"ad", &sealed).unwrap(), b"plaintext");
    assert!(aead_open(&[0u8; 32], 5, b"ad", &sealed).is_err());
    assert!(aead_open(&key, 6, b"ad", &sealed).is_err());
    assert!(aead_open(&key, 5, b"AD", &sealed).is_err());
    assert!(aead_seal(&key, COUNTER_LIMIT, b"", b"x").is_err());
    let max = COUNTER_LIMIT - 1;
    let sealed_max = aead_seal(&key, max, b"", b"x").unwrap();
    assert_eq!(aead_open(&key, max, b"", &sealed_max).unwrap(), b"x");
    assert_eq!(KEY_BYTES, 32);
}

#[test]
fn handshake_failure_poisons_state_and_debug_output_is_redacted() {
    let prologue = b"myrm-remote-e2ee/2";
    let (public, secret) = generate_keypair().unwrap();
    let secret_hex: String = secret.iter().map(|byte| format!("{byte:02x}")).collect();
    let mut initiator = Handshake::initiator(prologue, &public, None).unwrap();
    let hello = initiator.write_message(b"").unwrap();

    let mut responder = Handshake::responder(prologue, &secret, None).unwrap();
    let debug_responder = format!("{responder:?}");
    assert!(debug_responder.contains("[REDACTED]"));
    assert!(!debug_responder.contains(&secret_hex));
    assert!(responder.read_message(&[0u8; 10]).is_err());
    assert!(matches!(
        responder.read_message(&hello),
        Err(CoreError::InvalidHandshake { detail }) if detail.contains("poisoned")
    ));

    let mut responder = Handshake::responder(prologue, &secret, None).unwrap();
    assert!(responder.read_message(&hello).is_ok());
    let reply = responder.write_message(b"ok").unwrap();
    assert!(initiator.read_message(&reply).is_ok());
    let debug_initiator = format!("{initiator:?}");
    assert!(debug_initiator.contains("[REDACTED]"));
    assert!(!debug_initiator.contains(&secret_hex));

    let mut writer = Handshake::initiator(prologue, &public, None).unwrap();
    assert!(writer.write_message(&vec![0u8; 65_535]).is_err());
    assert!(matches!(
        writer.write_message(b"again"),
        Err(CoreError::InvalidHandshake { detail }) if detail.contains("poisoned")
    ));

    let keys = TransportKeys {
        initiator_to_responder: [1u8; 32],
        responder_to_initiator: [2u8; 32],
    };
    let debug_keys = format!("{keys:?}");
    assert!(debug_keys.contains("[REDACTED]"));
    assert!(!debug_keys.contains("010101"));
    assert!(!debug_keys.contains("020202"));
}
