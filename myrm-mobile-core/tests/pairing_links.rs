//! Pairing links, channel inference, fragment parsing and token claims.

use myrm_mobile_core::crypto::{b64url_encode, generate_keypair};
use myrm_mobile_core::pairing::MobileChannel;
use myrm_mobile_core::{encode_desktop_public_key, parse_pair_token_claims, parse_pairing_link};
use serde_json::json;

const DEVICE: &str = "abcdefghijklmnopqrstuv";

fn desktop_key() -> String {
    let (public, _) = generate_keypair().unwrap();
    encode_desktop_public_key(&public).unwrap()
}

fn pair_token() -> String {
    let body = json!({"chat_id": "c1", "purpose": "mobile_hub", "exp": 1_800_000_000i64, "iat": 1_799_996_400i64, "jti": "j-1"});
    format!(
        "{}.signature",
        b64url_encode(serde_json::to_vec(&body).unwrap().as_slice())
    )
}

#[test]
fn lan_tailscale_and_public_links_parse_the_secret_fragment_only() {
    assert_eq!(DEVICE.len(), 22);
    let key = desktop_key();
    let token = pair_token();
    let link =
        format!("http://192.168.1.8:8080/mobile/status/c1?view=live#e2ee={key}&pair={token}");
    let info = parse_pairing_link(link.clone()).unwrap();
    assert_eq!(info.original_url, link);
    assert_eq!(info.origin, "http://192.168.1.8:8080");
    assert_eq!(info.channel, MobileChannel::Lan);
    assert_eq!(info.relay_device_id, None);
    assert_eq!(info.landing_request_url, None);
    assert_eq!(info.target_path, "/mobile/status/c1");
    assert_eq!(
        info.target_url,
        "http://192.168.1.8:8080/mobile/status/c1?view=live"
    );
    assert_eq!(
        info.sanitized_url,
        format!("http://192.168.1.8:8080/mobile/status/c1?view=live#e2ee={key}")
    );
    assert!(!info.target_url.contains(&token));
    assert_eq!(info.desktop_public_key_b64.as_deref(), Some(key.as_str()));
    assert_eq!(info.pair_token.as_deref(), Some(token.as_str()));
    let claims = info.pair_token_claims.unwrap();
    assert_eq!(claims.chat_id.as_deref(), Some("c1"));
    assert_eq!(claims.purpose.as_deref(), Some("mobile_hub"));
    assert_eq!(claims.exp, Some(1_800_000_000));
    assert_eq!(claims.iat, Some(1_799_996_400));
    assert_eq!(claims.jti.as_deref(), Some("j-1"));

    let tailscale =
        parse_pairing_link("https://desktop.tail1234.ts.net/mobile#pair=tok".to_string()).unwrap();
    assert_eq!(tailscale.channel, MobileChannel::Tailscale);
    assert_eq!(tailscale.pair_token.as_deref(), Some("tok"));
    assert_eq!(tailscale.desktop_public_key_b64, None);
    let tailscale_ip = parse_pairing_link("http://100.64.0.5:8080/mobile".to_string()).unwrap();
    assert_eq!(tailscale_ip.channel, MobileChannel::Tailscale);
    let tunnel =
        parse_pairing_link("https://abc.trycloudflare.com/mobile#pair=tok".to_string()).unwrap();
    assert_eq!(tunnel.channel, MobileChannel::PublicTunnel);
    assert!(parse_pairing_link("http://abc.trycloudflare.com/mobile".to_string()).is_err());
    let lan = parse_pairing_link("http://desktop.local:3000/mobile".to_string()).unwrap();
    assert_eq!(lan.channel, MobileChannel::Lan);
    let loopback = parse_pairing_link("http://localhost:3000/mobile".to_string()).unwrap();
    assert_eq!(loopback.channel, MobileChannel::Lan);
    let lan_v6 = parse_pairing_link("http://[fd00::1]:8080/mobile".to_string()).unwrap();
    assert_eq!(lan_v6.channel, MobileChannel::Lan);
    let tailscale_v6 =
        parse_pairing_link("https://[fd7a:115c:a1e0::1]/mobile".to_string()).unwrap();
    assert_eq!(tailscale_v6.channel, MobileChannel::Tailscale);
    assert_eq!(
        parse_pairing_link("https://x.example/mobile".to_string())
            .unwrap()
            .channel,
        MobileChannel::PublicTunnel
    );
}

#[test]
fn relay_links_split_device_prefix_from_post_landing_path() {
    let key = desktop_key();
    let token = pair_token();
    let link = format!(
        "https://relay.example/d/{DEVICE}/mobile/status/c1?view=live#e2ee={key}&pair={token}"
    );
    let info = parse_pairing_link(link).unwrap();
    assert_eq!(info.channel, MobileChannel::SelfHostedRelay);
    assert_eq!(info.relay_device_id.as_deref(), Some(DEVICE));
    assert_eq!(
        info.landing_request_url.as_deref(),
        Some(format!("https://relay.example/d/{DEVICE}/mobile/status/c1?view=live").as_str())
    );
    assert_eq!(info.target_path, "/mobile/status/c1");
    assert_eq!(
        info.target_url,
        "https://relay.example/mobile/status/c1?view=live"
    );
    assert_eq!(
        info.sanitized_url,
        format!("https://relay.example/mobile/status/c1?view=live#e2ee={key}")
    );
    assert_eq!(info.query.as_deref(), Some("view=live"));

    let bare = parse_pairing_link(format!("https://relay.example/d/{DEVICE}#pair=tok")).unwrap();
    assert_eq!(bare.target_path, "/mobile");
    assert_eq!(bare.target_url, "https://relay.example/mobile");
    let slash = parse_pairing_link(format!("https://relay.example/d/{DEVICE}/#pair=tok")).unwrap();
    assert_eq!(slash.target_path, "/");
    let double_slash = parse_pairing_link(format!(
        "https://relay.example/d/{DEVICE}//evil?x=1#pair=tok"
    ))
    .unwrap();
    assert_eq!(double_slash.target_path, "/evil");
    assert_eq!(double_slash.target_url, "https://relay.example/evil?x=1");
    for bad in [
        "http://relay.example/d/abcdefghijklmnopqrstuv/mobile".to_string(),
        "https://relay.example/d/short/mobile".to_string(),
        "https://relay.example/d/abcdefghijklmnopqrstuv/\\evil".to_string(),
        "https://relay.example/d/abcdefghijklmnopqrstuv/mobile\n".to_string(),
    ] {
        assert!(
            parse_pairing_link(bad.clone()).is_err(),
            "relay link {bad:?} must fail"
        );
    }
}

#[test]
fn fragment_and_key_edge_cases_are_strict_and_query_tokens_do_not_count() {
    let token = pair_token();
    let key = desktop_key();
    let encoded_key = format!("%{:02X}{}", key.as_bytes()[0], &key[1..]);
    let info = parse_pairing_link(format!(
        "https://example.test/mobile?pair=in-query#pair={token}&e2ee={encoded_key}&note=a%2Bb"
    ))
    .unwrap();
    assert_eq!(info.pair_token.as_deref(), Some(token.as_str()));
    assert_eq!(info.desktop_public_key_b64.as_deref(), Some(key.as_str()));
    assert!(info.sanitized_url.contains("note=a%2Bb"));
    let sanitized_fragment = info.sanitized_url.split_once('#').unwrap().1;
    assert!(!sanitized_fragment.contains("pair="));
    assert!(!sanitized_fragment.contains(&token));
    let no_fragment =
        parse_pairing_link("https://example.test/mobile?pair=tok".to_string()).unwrap();
    assert_eq!(no_fragment.pair_token, None);
    assert_eq!(no_fragment.desktop_public_key_b64, None);
    assert_eq!(
        no_fragment.sanitized_url,
        "https://example.test/mobile?pair=tok"
    );
    assert!(parse_pairing_link("ftp://example.test/mobile".to_string()).is_err());
    assert!(parse_pairing_link("https://user:pass@example.test/mobile".to_string()).is_err());
    assert!(
        parse_pairing_link("https://example.test/mobile#e2ee=not-base64!".to_string()).is_err()
    );
    assert!(parse_pairing_link("https://example.test/mobile#e2ee=AAAA".to_string()).is_err());
    assert!(parse_pairing_link("not a url".to_string()).is_err());
    assert_eq!(parse_pair_token_claims("garbage".to_string()), None);
    assert_eq!(parse_pair_token_claims("not-json.sig".to_string()), None);
}
