//! Host-injected credential storage. The core never writes secrets to disk itself.

/// Implemented by iOS (Keychain) and Android (Keystore-backed storage) hosts.
///
/// Keys are namespaced by the core as `myrm-mobile-core:<profile_id>:<field>`. Returning `None` for an absent key
/// is expected; persistence failures are the host's responsibility and should be handled inside the host store.
#[uniffi::export(callback_interface)]
pub trait CredentialStore: Send + Sync {
    fn load(&self, key: String) -> Option<String>;
    fn save(&self, key: String, value: String);
    fn delete(&self, key: String);
}

pub(crate) const KEY_DESKTOP_PUBLIC_KEY: &str = "desktop_public_key";
pub(crate) const KEY_PAIR_TOKEN: &str = "pair_token";
pub(crate) const KEY_CLOUD_BEARER_TOKEN: &str = "bearer_token";

pub(crate) fn credential_key(profile_id: &str, field: &str) -> String {
    format!("myrm-mobile-core:{profile_id}:{field}")
}

/// Cloud credentials live under a distinct `cloud:<profile_id>` namespace so an identical profile id cannot collide
/// with the self-hosted E2EE pairing keys (`desktop_public_key` / `pair_token`).
pub(crate) fn cloud_credential_key(profile_id: &str, field: &str) -> String {
    format!("myrm-mobile-core:cloud:{profile_id}:{field}")
}
