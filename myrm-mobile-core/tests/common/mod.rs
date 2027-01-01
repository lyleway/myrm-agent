//! Shared test support: in-memory credential store and Python server / HTTP client modules.

#![allow(dead_code)]

pub mod http_client;
pub mod interop;
pub mod json;
pub mod python_server;

use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use myrm_mobile_core::CredentialStore;

#[derive(Clone, Default)]
pub struct MemoryCredentialStore {
    entries: Arc<Mutex<HashMap<String, String>>>,
}

impl MemoryCredentialStore {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn get(&self, key: &str) -> Option<String> {
        self.entries.lock().expect("store lock").get(key).cloned()
    }

    pub fn contains(&self, key: &str) -> bool {
        self.entries.lock().expect("store lock").contains_key(key)
    }
}

impl CredentialStore for MemoryCredentialStore {
    fn load(&self, key: String) -> Option<String> {
        self.get(&key)
    }

    fn save(&self, key: String, value: String) {
        self.entries.lock().expect("store lock").insert(key, value);
    }

    fn delete(&self, key: String) {
        self.entries.lock().expect("store lock").remove(&key);
    }
}
