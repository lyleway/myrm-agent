//! Relay wire codec against `shared/config/relay_wire_vectors.json`: exact bytes and malformed inputs.

use myrm_mobile_core::relay::wire::{
    decode_frame, encode_credit, encode_frame, encode_head, encode_open, encode_reset,
    parse_credit, parse_head, parse_open, parse_reset, Frame, Kind, OpenRequest, Reset,
    ResponseHead, MAX_CHUNK, MAX_CONTROL_BYTES, SUBPROTOCOL, WINDOW,
};
use serde_json::Value;

fn vectors() -> Value {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../shared/config/relay_wire_vectors.json");
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

fn hex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(&text[index..index + 2], 16).unwrap())
        .collect()
}

fn pairs(value: &Value) -> Vec<(String, String)> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|pair| {
            let items = pair.as_array().unwrap();
            (
                items[0].as_str().unwrap().to_string(),
                items[1].as_str().unwrap().to_string(),
            )
        })
        .collect()
}

#[test]
fn every_frame_decodes_re_encodes_to_exact_vector_bytes() {
    let document = vectors();
    let frames = document["frames"].as_array().unwrap();
    assert_eq!(frames.len(), 8);
    for entry in frames {
        let raw = hex(entry["hex"].as_str().unwrap());
        let frame = decode_frame(&raw).unwrap();
        assert_eq!(
            frame.kind,
            Kind::from_name(entry["kind"].as_str().unwrap()).unwrap()
        );
        assert_eq!(frame.stream, entry["stream"].as_u64().unwrap() as u32);
        assert_eq!(encode_frame(&frame), raw);
        if let Some(fields) = entry.get("json") {
            match frame.kind {
                Kind::Open => {
                    let parsed = parse_open(&frame.payload).unwrap();
                    assert_eq!(parsed.method, fields["method"].as_str().unwrap());
                    assert_eq!(parsed.target, fields["target"].as_str().unwrap());
                    assert_eq!(parsed.peer, fields["peer"].as_str().unwrap());
                    assert_eq!(parsed.headers, pairs(&fields["headers"]));
                    assert_eq!(encode_open(&parsed), frame.payload);
                }
                Kind::Head => {
                    let parsed = parse_head(&frame.payload).unwrap();
                    assert_eq!(u64::from(parsed.status), fields["status"].as_u64().unwrap());
                    assert_eq!(parsed.headers, pairs(&fields["headers"]));
                    assert_eq!(encode_head(&parsed), frame.payload);
                }
                Kind::Reset => {
                    let parsed = parse_reset(&frame.payload).unwrap();
                    assert_eq!(parsed.code, fields["code"].as_str().unwrap());
                    assert_eq!(parsed.message, fields["message"].as_str().unwrap());
                    assert_eq!(encode_reset(&parsed), frame.payload);
                }
                Kind::Credit => {
                    let amount = parse_credit(&frame.payload).unwrap();
                    assert_eq!(u64::from(amount), entry["amount"].as_u64().unwrap());
                    assert_eq!(encode_credit(amount), frame.payload);
                }
                Kind::Data | Kind::End => assert_eq!(frame.payload, raw[5..].to_vec()),
            }
        }
    }
}

#[test]
fn constants_match_the_shared_vector_file() {
    let document = vectors();
    let constants = &document["constants"];
    assert_eq!(constants["max_chunk"].as_u64().unwrap() as usize, MAX_CHUNK);
    assert_eq!(constants["window"].as_u64().unwrap() as u32, WINDOW);
    assert_eq!(
        constants["max_control_bytes"].as_u64().unwrap() as usize,
        MAX_CONTROL_BYTES
    );
    assert_eq!(document["subprotocol"].as_str().unwrap(), SUBPROTOCOL);
}

#[test]
fn every_malformed_vector_is_refused() {
    let document = vectors();
    let malformed = document["malformed"].as_array().unwrap();
    assert_eq!(malformed.len(), 10);
    for entry in malformed {
        let raw = hex(entry["hex"].as_str().unwrap());
        let parse = entry.get("parse").and_then(Value::as_str);
        let result = match parse {
            None => decode_frame(&raw).map(|_| ()),
            Some("open") => {
                decode_frame(&raw).and_then(|frame| parse_open(&frame.payload).map(|_| ()))
            }
            Some("head") => {
                decode_frame(&raw).and_then(|frame| parse_head(&frame.payload).map(|_| ()))
            }
            Some("reset") => {
                decode_frame(&raw).and_then(|frame| parse_reset(&frame.payload).map(|_| ()))
            }
            Some("credit") => {
                decode_frame(&raw).and_then(|frame| parse_credit(&frame.payload).map(|_| ()))
            }
            Some(other) => panic!("unknown parse kind {other}"),
        };
        assert!(
            result.is_err(),
            "malformed vector {} must be refused",
            entry["name"]
        );
    }
}

#[test]
fn round_trip_extra_fields_and_boundaries() {
    let request = OpenRequest {
        method: "POST".into(),
        target: "/a?b=c".into(),
        headers: vec![("x".into(), "1".into()), ("x".into(), "2".into())],
        peer: "198.51.100.2".into(),
    };
    assert_eq!(parse_open(&encode_open(&request)).unwrap(), request);
    let head = ResponseHead {
        status: 204,
        headers: vec![],
    };
    assert_eq!(parse_head(&encode_head(&head)).unwrap(), head);
    let reset = Reset {
        code: "busy".into(),
        message: "later".into(),
    };
    assert_eq!(parse_reset(&encode_reset(&reset)).unwrap(), reset);
    assert_eq!(parse_credit(&encode_credit(7)).unwrap(), 7);
    let frame = Frame {
        kind: Kind::Credit,
        stream: u32::MAX,
        payload: encode_credit(3),
    };
    assert_eq!(decode_frame(&encode_frame(&frame)).unwrap(), frame);
    assert!(parse_credit(&[0, 0, 1]).is_err());
    assert!(parse_head(br#"{"headers":[],"status":600}"#).is_err());
    assert!(parse_head(br#"{"headers":[],"status":99}"#).is_err());
    assert!(parse_head(br#"{"headers":[],"status":true}"#).is_err());
    assert!(parse_reset(br#"{"code":"x"}"#).is_err());
    assert!(parse_open(br#"{"headers":[["a"]],"method":"GET","peer":"x","target":"/"}"#).is_err());
    assert!(decode_frame(&[1, 0]).is_err());
    assert!(decode_frame(&[0, 0, 0, 0, 1]).is_err());
}
