//! Transport frame vectors, replay window, AEAD context binding and envelope encoding.

use myrm_mobile_core::crypto::{
    aead_open, aead_seal, b64url_decode, b64url_encode, parse_envelope, E2EESession, FrameContext,
    FrameKind, FrameReceiver, FrameSender, ReplayWindow, TransportKeys, COUNTER_LIMIT,
    FRAME_VERSION, KEY_BYTES, REPLAY_WINDOW_SIZE,
};
use serde_json::Value;

fn transport_vectors() -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../shared/config/e2ee_noise_vectors.json");
    let document: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    document["transport"].clone()
}

fn hex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(&text[index..index + 2], 16).unwrap())
        .collect()
}

fn key32(bytes: &[u8]) -> [u8; KEY_BYTES] {
    <[u8; KEY_BYTES]>::try_from(bytes).unwrap()
}

fn kind_of(name: &str) -> FrameKind {
    match name {
        "body" => FrameKind::Body,
        "pair" => FrameKind::Pair,
        "json" => FrameKind::Json,
        "event" => FrameKind::Event,
        other => panic!("unknown kind {other}"),
    }
}

fn vector_key(transport: &Value, direction: &str) -> [u8; KEY_BYTES] {
    key32(&hex(transport[format!("key_{direction}").as_str()]
        .as_str()
        .unwrap()))
}

#[test]
fn shared_transport_frames_open_and_seal_byte_for_byte() {
    let transport = transport_vectors();
    let frames = transport["frames"].as_array().unwrap();
    assert!(frames.len() >= 7);
    for vector in frames {
        let kind = kind_of(vector["kind"].as_str().unwrap());
        let key = vector_key(&transport, vector["direction"].as_str().unwrap());
        let context = FrameContext {
            method: vector["method"].as_str().unwrap().to_string(),
            path: vector["path"].as_str().unwrap().to_string(),
        };
        let ad = context.associated_data(kind);
        let frame = hex(vector["frame"].as_str().unwrap());
        let receiver = FrameReceiver::with_default_window(key).unwrap();
        let plaintext = receiver.open(&frame, &ad).expect("vector frame opens");
        assert_eq!(
            String::from_utf8(plaintext).unwrap(),
            vector["plaintext"].as_str().unwrap()
        );

        let counter = vector["counter"].as_u64().unwrap();
        let mut expected = counter.to_le_bytes().to_vec();
        let sealed = aead_seal(
            &key,
            counter,
            &ad,
            vector["plaintext"].as_str().unwrap().as_bytes(),
        )
        .unwrap();
        expected.extend_from_slice(&sealed);
        let expected_hex: String = expected.iter().map(|byte| format!("{byte:02x}")).collect();
        assert_eq!(expected_hex, vector["frame"].as_str().unwrap());
    }
}

#[test]
fn sender_and_receiver_keep_counter_and_replay_semantics() {
    let key = [7u8; KEY_BYTES];
    let context = FrameContext {
        method: "POST".to_string(),
        path: "/api/v1/chats/c1".to_string(),
    };
    let ad = context.associated_data(FrameKind::Body);
    let sender = FrameSender::new(key);
    let receiver = FrameReceiver::with_default_window(key).unwrap();
    let frames: Vec<Vec<u8>> = (0..5)
        .map(|index| sender.seal(format!("m{index}").as_bytes(), &ad).unwrap())
        .collect();
    for (index, frame) in frames.iter().enumerate() {
        assert_eq!(
            u64::from_le_bytes(frame[..8].try_into().unwrap()),
            index as u64
        );
    }
    for index in [3usize, 0, 4, 1, 2] {
        assert_eq!(
            receiver.open(&frames[index], &ad).unwrap(),
            format!("m{index}").as_bytes()
        );
    }
    assert!(receiver.open(&frames[0], &ad).is_err());
    assert!(receiver.open(&[0u8; 23], &ad).is_err());
    let beyond = (COUNTER_LIMIT)
        .to_le_bytes()
        .into_iter()
        .chain(vec![0u8; 32])
        .collect::<Vec<_>>();
    assert!(receiver.open(&beyond, &ad).is_err());
}

#[test]
fn window_edges_and_forgery_rules() {
    let key = [11u8; KEY_BYTES];
    let context = FrameContext {
        method: "GET".to_string(),
        path: "/api/v1/chats".to_string(),
    };
    let ad = context.associated_data(FrameKind::Json);
    let sender = FrameSender::new(key);
    let receiver = FrameReceiver::new(key, 64).unwrap();
    let old = sender.seal(b"old", &ad).unwrap();
    for _ in 0..64 {
        sender.seal(b"skipped", &ad).unwrap();
    }
    let newest = sender.seal(b"new", &ad).unwrap();
    assert_eq!(receiver.open(&newest, &ad).unwrap(), b"new");
    assert!(receiver.open(&old, &ad).is_err());

    let sender = FrameSender::new(key);
    let receiver = FrameReceiver::new(key, 64).unwrap();
    let oldest = sender.seal(b"oldest", &ad).unwrap();
    for _ in 0..62 {
        sender.seal(b"skipped", &ad).unwrap();
    }
    let newest = sender.seal(b"new", &ad).unwrap();
    receiver.open(&newest, &ad).unwrap();
    assert_eq!(receiver.open(&oldest, &ad).unwrap(), b"oldest");

    let sender = FrameSender::new(key);
    let receiver = FrameReceiver::with_default_window(key).unwrap();
    let slow = sender.seal(b"slow", &ad).unwrap();
    for _ in 0..20_000 {
        sender.seal(b"event", &ad).unwrap();
    }
    let newest = sender.seal(b"newest", &ad).unwrap();
    receiver.open(&newest, &ad).unwrap();
    assert_eq!(receiver.open(&slow, &ad).unwrap(), b"slow");
    let window_size = REPLAY_WINDOW_SIZE;
    assert!(window_size > 20_000);
}

#[test]
fn forgery_and_failed_auth_do_not_move_window() {
    let key = [13u8; KEY_BYTES];
    let context = FrameContext {
        method: "GET".to_string(),
        path: "/api/v1/x".to_string(),
    };
    let ad = context.associated_data(FrameKind::Json);
    let sender = FrameSender::new(key);
    let receiver = FrameReceiver::with_default_window(key).unwrap();
    let first = sender.seal(b"first", &ad).unwrap();
    let mut forged = (COUNTER_LIMIT - 1).to_le_bytes().to_vec();
    forged.extend_from_slice(&[0u8; 32]);
    assert!(receiver.open(&forged, &ad).is_err());
    assert_eq!(receiver.open(&first, &ad).unwrap(), b"first");

    let sender = FrameSender::new(key);
    let receiver = FrameReceiver::with_default_window(key).unwrap();
    let frame = sender.seal(b"x", &ad).unwrap();
    let wrong_kind = context.associated_data(FrameKind::Body);
    assert!(receiver.open(&frame, &wrong_kind).is_err());
    assert_eq!(receiver.open(&frame, &ad).unwrap(), b"x");
    assert!(receiver.open(&frame, &ad).is_err());
}

#[test]
fn every_flipped_byte_and_wrong_context_is_refused() {
    let key = [17u8; KEY_BYTES];
    let context = FrameContext {
        method: "POST".to_string(),
        path: "/api/v1/chats/c1".to_string(),
    };
    let sender = FrameSender::new(key);
    let frame = sender
        .seal(b"payload", &context.associated_data(FrameKind::Body))
        .unwrap();
    for index in 0..frame.len() {
        let mut tampered = frame.clone();
        tampered[index] ^= 1;
        let receiver = FrameReceiver::with_default_window(key).unwrap();
        assert!(receiver
            .open(&tampered, &context.associated_data(FrameKind::Body))
            .is_err());
    }
    let receiver = FrameReceiver::with_default_window(key).unwrap();
    assert_eq!(
        receiver
            .open(&frame, &context.associated_data(FrameKind::Body))
            .unwrap(),
        b"payload"
    );

    let sender = FrameSender::new(key);
    let frame = sender
        .seal(b"x", &context.associated_data(FrameKind::Body))
        .unwrap();
    for (kind, other) in [
        (
            FrameKind::Json,
            FrameContext {
                method: "POST".into(),
                path: "/api/v1/chats/c1".into(),
            },
        ),
        (
            FrameKind::Pair,
            FrameContext {
                method: "POST".into(),
                path: "/api/v1/chats/c1".into(),
            },
        ),
        (
            FrameKind::Event,
            FrameContext {
                method: "POST".into(),
                path: "/api/v1/chats/c1".into(),
            },
        ),
        (
            FrameKind::Body,
            FrameContext {
                method: "PUT".into(),
                path: "/api/v1/chats/c1".into(),
            },
        ),
        (
            FrameKind::Body,
            FrameContext {
                method: "POST".into(),
                path: "/api/v1/chats/c2".into(),
            },
        ),
        (
            FrameKind::Body,
            FrameContext {
                method: "POST".into(),
                path: "/api/v1/chats/c1/".into(),
            },
        ),
    ] {
        let receiver = FrameReceiver::with_default_window(key).unwrap();
        assert!(receiver.open(&frame, &other.associated_data(kind)).is_err());
    }
    let other_key = FrameReceiver::with_default_window([19u8; KEY_BYTES]).unwrap();
    assert!(other_key
        .open(&frame, &context.associated_data(FrameKind::Body))
        .is_err());
}

#[test]
fn method_case_and_unicode_paths_bind_as_vectors_do() {
    let key = [23u8; KEY_BYTES];
    let lower = FrameContext {
        method: "patch".to_string(),
        path: "/api/v1/chats/你好".to_string(),
    };
    let upper = FrameContext {
        method: "PATCH".to_string(),
        path: "/api/v1/chats/你好".to_string(),
    };
    assert_eq!(
        lower.associated_data(FrameKind::Body),
        upper.associated_data(FrameKind::Body)
    );
    let sender = FrameSender::new(key);
    let frame = sender
        .seal(b"x", &lower.associated_data(FrameKind::Body))
        .unwrap();
    let receiver = FrameReceiver::with_default_window(key).unwrap();
    assert_eq!(
        receiver
            .open(&frame, &upper.associated_data(FrameKind::Body))
            .unwrap(),
        b"x"
    );
    assert_eq!(
        aead_open(&key, 0, b"ad", &aead_seal(&key, 0, b"ad", b"m").unwrap()).unwrap(),
        b"m"
    );
}

#[test]
fn replay_window_matches_a_naive_model() {
    let mut rng = 0x1234_5678_9abc_def0u64;
    let mut next = move || {
        rng = rng
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        (rng >> 33) as usize
    };
    for _seed in 0..20 {
        let size = 16usize;
        let mut window = ReplayWindow::new(size).unwrap();
        let mut seen = std::collections::HashSet::new();
        let mut top: i64 = -1;
        for _ in 0..400 {
            let choices: [i64; 11] = [-40, -17, -16, -15, -3, -1, 0, 1, 2, 5, 16];
            let delta = choices[next() % choices.len()];
            let base = if top >= 0 { top } else { 0 };
            let counter = (base + delta).max(0) as u64;
            let offset = top - counter as i64;
            let expected = counter as i64 > top
                || (offset >= 0 && offset < size as i64 && !seen.contains(&counter));
            assert_eq!(window.accepts(counter), expected);
            if expected && (next() % 100) < 85 {
                window.commit(counter);
                seen.insert(counter);
                top = top.max(counter as i64);
            }
        }
        assert!(!window.accepts(COUNTER_LIMIT));
        assert!(window.accepts(COUNTER_LIMIT - 1));
        assert!(!ReplayWindow::new(0).is_ok());
    }
}

#[test]
fn envelope_and_base64_contract() {
    let keys = TransportKeys {
        initiator_to_responder: [1u8; 32],
        responder_to_initiator: [2u8; 32],
    };
    let session = E2EESession::new("session-1".to_string(), Some([3u8; 32]), keys).unwrap();
    let context = FrameContext {
        method: "GET".to_string(),
        path: "/api/v1/chat".to_string(),
    };
    let sender = FrameSender::new([2u8; 32]);
    let sealed = sender
        .seal(b"{\"ok\":true}", &context.associated_data(FrameKind::Json))
        .unwrap();
    let envelope = format!("{{\"v\":2,\"c\":\"{}\"}}", b64url_encode(&sealed));
    assert!(envelope.starts_with("{\"v\":2,\"c\":\""));
    let frame = parse_envelope(&envelope).unwrap();
    assert_eq!(
        session.open(FrameKind::Json, &context, &frame).unwrap(),
        b"{\"ok\":true}"
    );
    let sealed = session
        .seal_envelope(FrameKind::Json, &context, b"{\"ok\":true}")
        .unwrap();
    assert!(sealed.starts_with("{\"v\":2,\"c\":\""));
    assert_eq!(
        parse_envelope("{\"v\":2,\"c\":\"abc\",\"extra\":1}").unwrap(),
        "abc"
    );
    for bad in [
        "",
        "not-json",
        "[]",
        "{\"v\":1,\"c\":\"abc\"}",
        "{\"v\":3,\"c\":\"abc\"}",
        "{\"v\":2}",
        "{\"v\":2,\"c\":\"\"}",
        "{\"v\":2,\"c\":5}",
    ] {
        assert!(parse_envelope(bad).is_err(), "should reject {bad:?}");
    }
    assert_eq!(FRAME_VERSION, 2);
    let encoded = b64url_encode(&[0xfb, 0xef, 0x01]);
    assert!(!encoded.contains('='));
    assert_eq!(b64url_decode(&encoded).unwrap(), vec![0xfb, 0xef, 0x01]);
    let two = b64url_encode(&[0xfb, 0xef]);
    assert_eq!(b64url_decode(&format!("{two}=")).unwrap(), vec![0xfb, 0xef]);
    assert_eq!(b64url_decode("--8=").unwrap(), vec![0xfb, 0xef]);
    assert_eq!(b64url_decode("__8B").unwrap(), vec![0xff, 0xff, 0x01]);
    assert_eq!(b64url_decode("//8B").unwrap(), vec![0xff, 0xff, 0x01]);
    for bad in ["*", "a", "abcde", "é"] {
        assert!(b64url_decode(bad).is_err(), "should reject {bad:?}");
    }
}
