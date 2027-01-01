//! Verified connection to a user-level managed local service.
//!
//! [INPUT]
//! - `{effective_data_dir}/service_owner.json` (POS: record published by the backend after locks and bind)
//! - loopback `GET /api/v1/health` JSON (`service_identity`, POS: live server proof matching the record)
//!
//! [OUTPUT]
//! - `LocalServiceProbe` / `LocalServiceState`: three-state identity result (none / verified / conflict) shared across
//!   desktop startup, remote-follow switching and the static SPA server
//! - `discover_local_service`: reads the record and verifies it against the live server before any IPC trusts it
//!
//! [POS]
//! Independent local identity check for desktop/service coexistence. `remote_follow` only stores a boolean intent and
//! never proves service ownership; this module requires the loopback health payload to match the on-disk record
//! (instance id, pid, boot, started) and fails closed as `UnverifiedConflict` for malformed, stale or mismatched data.

use std::fs;
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Deserialize;
use tauri::{AppHandle, Manager};

const RECORD_FILE_NAME: &str = "service_owner.json";
const MAX_RECORD_BYTES: u64 = 64 * 1024;
const LOOPBACK_TCP_TIMEOUT: Duration = Duration::from_millis(500);
const LOOPBACK_READ_TIMEOUT: Duration = Duration::from_millis(700);
const MAX_HEALTH_RESPONSE_BYTES: usize = 64 * 1024;

#[derive(Debug, Clone, PartialEq)]
pub struct LocalServiceInfo {
    pub host: String,
    pub port: u16,
    pub pid: u32,
    pub instance_id: String,
}

#[derive(Debug, Clone, PartialEq, Default)]
pub enum LocalServiceProbe {
    #[default]
    None,
    Verified(LocalServiceInfo),
    UnverifiedConflict(String),
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
struct ServiceIdentity {
    instance_id: String,
    pid: u32,
    boot: f64,
    started: f64,
}

#[derive(Debug, Deserialize)]
struct ServiceRecordFile {
    schema: u32,
    kind: String,
    pid: u32,
    boot: f64,
    started: f64,
    host: String,
    port: u16,
    data_dir: String,
    instance_id: String,
}

#[derive(Debug, Clone, PartialEq)]
struct ServiceRecord {
    pid: u32,
    boot: f64,
    started: f64,
    host: String,
    port: u16,
    instance_id: String,
}

#[derive(Debug, Deserialize)]
struct HealthPayload {
    status: Option<String>,
    service_identity: Option<ServiceIdentity>,
}

#[derive(Default)]
struct LocalServiceStateInner {
    resolved: bool,
    probe: LocalServiceProbe,
}

#[derive(Clone, Default)]
pub struct LocalServiceState {
    inner: Arc<Mutex<LocalServiceStateInner>>,
}

impl LocalServiceState {
    pub fn pending() -> Self {
        Self::default()
    }

    #[cfg(test)]
    pub fn resolved(probe: LocalServiceProbe) -> Self {
        let state = Self::pending();
        state.resolve(probe);
        state
    }

    #[cfg(test)]
    pub fn verified(info: LocalServiceInfo) -> Self {
        Self::resolved(LocalServiceProbe::Verified(info))
    }

    pub fn resolve(&self, probe: LocalServiceProbe) {
        if let Ok(mut guard) = self.inner.lock() {
            guard.probe = probe;
            guard.resolved = true;
        }
    }

    pub fn is_resolved(&self) -> bool {
        self.inner
            .lock()
            .map(|guard| guard.resolved)
            .unwrap_or(true)
    }

    pub fn probe(&self) -> LocalServiceProbe {
        match self.inner.lock() {
            Ok(guard) if guard.resolved => guard.probe.clone(),
            _ => LocalServiceProbe::None,
        }
    }

    pub fn get(&self) -> Option<LocalServiceInfo> {
        match self.probe() {
            LocalServiceProbe::Verified(info) => Some(info),
            _ => None,
        }
    }

    pub fn port(&self) -> Option<u16> {
        self.get().map(|info| info.port)
    }

    pub fn conflict_reason(&self) -> Option<String> {
        match self.probe() {
            LocalServiceProbe::UnverifiedConflict(reason) => Some(reason),
            _ => None,
        }
    }
}

fn record_path(data_dir: &Path) -> PathBuf {
    data_dir.join(RECORD_FILE_NAME)
}

fn same_dir(recorded: &str, expected: &Path) -> bool {
    let recorded_path = Path::new(recorded);
    if recorded_path == expected {
        return true;
    }
    match (fs::canonicalize(recorded_path), fs::canonicalize(expected)) {
        (Ok(left), Ok(right)) => left == right,
        _ => false,
    }
}

fn validate_record(
    raw: ServiceRecordFile,
    expected_data_dir: &Path,
) -> Result<ServiceRecord, String> {
    if raw.schema != 1 || raw.kind != "myrm-service" {
        return Err("service identity schema/kind is not supported".to_string());
    }
    if raw.pid == 0 || !raw.boot.is_finite() || raw.boot <= 0.0 {
        return Err("service identity has an invalid pid/boot".to_string());
    }
    if !raw.started.is_finite() || raw.started <= 0.0 {
        return Err("service identity has an invalid process start time".to_string());
    }
    if raw.host != "127.0.0.1" || raw.port == 0 || raw.instance_id.trim().is_empty() {
        return Err("service identity has an invalid host/port/instance id".to_string());
    }
    if !same_dir(&raw.data_dir, expected_data_dir) {
        return Err("service identity belongs to a different data directory".to_string());
    }
    Ok(ServiceRecord {
        pid: raw.pid,
        boot: raw.boot,
        started: raw.started,
        host: raw.host,
        port: raw.port,
        instance_id: raw.instance_id,
    })
}

fn load_service_record(data_dir: &Path) -> Result<ServiceRecord, String> {
    let path = record_path(data_dir);
    let metadata =
        fs::metadata(&path).map_err(|error| format!("cannot read service identity: {error}"))?;
    if !metadata.is_file() || metadata.len() > MAX_RECORD_BYTES {
        return Err("service identity is not a bounded regular file".to_string());
    }
    let text = fs::read_to_string(&path)
        .map_err(|error| format!("cannot read service identity: {error}"))?;
    let parsed: ServiceRecordFile = serde_json::from_str(&text)
        .map_err(|error| format!("service identity is malformed: {error}"))?;
    validate_record(parsed, data_dir)
}

fn identity_matches(record: &ServiceRecord, identity: &ServiceIdentity) -> bool {
    identity.instance_id == record.instance_id
        && identity.pid == record.pid
        && (identity.boot - record.boot).abs() <= 0.01
        && (identity.started - record.started).abs() <= 0.01
}

fn fetch_service_identity(port: u16) -> Option<ServiceIdentity> {
    let addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port);
    let mut stream = TcpStream::connect_timeout(&addr, LOOPBACK_TCP_TIMEOUT).ok()?;
    stream.set_read_timeout(Some(LOOPBACK_READ_TIMEOUT)).ok()?;
    stream.set_write_timeout(Some(LOOPBACK_TCP_TIMEOUT)).ok()?;
    let request = format!(
        "GET /api/v1/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAccept: application/json\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut raw = Vec::new();
    let mut buffer = [0u8; 1024];
    loop {
        match stream.read(&mut buffer) {
            Ok(0) => break,
            Ok(read) => {
                raw.extend_from_slice(&buffer[..read]);
                if raw.len() > MAX_HEALTH_RESPONSE_BYTES {
                    return None;
                }
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => break,
        }
    }
    let text = String::from_utf8(raw).ok()?;
    let (headers, body) = text.split_once("\r\n\r\n")?;
    let status_line = headers.lines().next()?;
    if !(status_line.starts_with("HTTP/1.1 200") || status_line.starts_with("HTTP/1.0 200")) {
        return None;
    }
    if headers
        .to_ascii_lowercase()
        .contains("transfer-encoding: chunked")
    {
        return None;
    }
    let payload: HealthPayload = serde_json::from_str(body).ok()?;
    if payload.status.as_deref() != Some("healthy") {
        return None;
    }
    payload.service_identity
}

/// Verify the on-disk record against the live loopback health payload. Missing record means no service;
/// a present but unverifiable record is an explicit conflict so the desktop refuses to spawn a second backend.
pub fn discover_local_service(data_dir: &Path) -> LocalServiceProbe {
    let path = record_path(data_dir);
    if !path.exists() {
        return LocalServiceProbe::None;
    }
    let record = match load_service_record(data_dir) {
        Ok(record) => record,
        Err(reason) => return LocalServiceProbe::UnverifiedConflict(reason),
    };
    let Some(identity) = fetch_service_identity(record.port) else {
        return LocalServiceProbe::UnverifiedConflict(format!(
            "service_owner.json declares port {} but the live loopback health proof was unavailable",
            record.port
        ));
    };
    if !identity_matches(&record, &identity) {
        return LocalServiceProbe::UnverifiedConflict(format!(
            "service_owner.json identity does not match the live server on port {}",
            record.port
        ));
    }
    LocalServiceProbe::Verified(LocalServiceInfo {
        host: record.host,
        port: record.port,
        pid: record.pid,
        instance_id: record.instance_id,
    })
}

pub fn current_local_service<R: tauri::Runtime>(app: &AppHandle<R>) -> Option<LocalServiceInfo> {
    app.try_state::<LocalServiceState>()
        .and_then(|state| state.get())
}

pub fn current_local_service_port<R: tauri::Runtime>(app: &AppHandle<R>) -> Option<u16> {
    app.try_state::<LocalServiceState>()
        .and_then(|state| state.port())
}

pub fn current_local_service_conflict<R: tauri::Runtime>(app: &AppHandle<R>) -> Option<String> {
    app.try_state::<LocalServiceState>()
        .and_then(|state| state.conflict_reason())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    static NEXT_TEMP: AtomicUsize = AtomicUsize::new(0);

    fn temp_data_dir() -> PathBuf {
        let id = NEXT_TEMP.fetch_add(1, Ordering::SeqCst);
        let dir =
            std::env::temp_dir().join(format!("myrm-local-service-{}-{id}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("temp dir");
        dir
    }

    fn write_record(dir: &Path, port: u16, instance_id: &str) {
        let payload = serde_json::json!({
            "schema": 1,
            "kind": "myrm-service",
            "pid": 4321,
            "boot": 100.0,
            "started": 200.0,
            "host": "127.0.0.1",
            "port": port,
            "data_dir": dir.to_string_lossy(),
            "instance_id": instance_id,
        });
        fs::write(record_path(dir), payload.to_string()).expect("write record");
    }

    fn serve_health(identity: Option<serde_json::Value>) -> (u16, std::thread::JoinHandle<()>) {
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).expect("bind");
        let port = listener.local_addr().expect("addr").port();
        let handle = std::thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut request = [0u8; 1024];
                let _ = stream.read(&mut request);
                let body = match identity {
                    Some(identity) => serde_json::json!({
                        "status": "healthy",
                        "service_identity": identity,
                    })
                    .to_string(),
                    None => serde_json::json!({"status": "healthy"}).to_string(),
                };
                let response = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                    body.len(),
                    body
                );
                let _ = stream.write_all(response.as_bytes());
            }
        });
        (port, handle)
    }

    #[test]
    fn missing_record_is_none_and_verified_loopback_identity_is_accepted() {
        let empty = temp_data_dir();
        assert_eq!(discover_local_service(&empty), LocalServiceProbe::None);
        let _ = fs::remove_dir_all(&empty);

        let dir = temp_data_dir();
        let identity = serde_json::json!({
            "instance_id": "abc123",
            "pid": 4321,
            "boot": 100.0,
            "started": 200.0,
        });
        let (port, handle) = serve_health(Some(identity));
        write_record(&dir, port, "abc123");
        let probe = discover_local_service(&dir);
        let LocalServiceProbe::Verified(info) = probe else {
            panic!("expected verified service, got {probe:?}");
        };
        assert_eq!(info.port, port);
        assert_eq!(info.pid, 4321);
        assert_eq!(info.instance_id, "abc123");
        handle.join().expect("server joined");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn identity_mismatch_and_missing_health_proof_are_unverified_conflicts() {
        let dir = temp_data_dir();
        let (port, handle) = serve_health(Some(serde_json::json!({
            "instance_id": "other",
            "pid": 4321,
            "boot": 100.0,
            "started": 200.0,
        })));
        write_record(&dir, port, "abc123");
        assert!(matches!(
            discover_local_service(&dir),
            LocalServiceProbe::UnverifiedConflict(_)
        ));
        handle.join().expect("server joined");
        let _ = fs::remove_dir_all(&dir);

        let dir2 = temp_data_dir();
        let (port2, handle2) = serve_health(None);
        write_record(&dir2, port2, "abc123");
        assert!(matches!(
            discover_local_service(&dir2),
            LocalServiceProbe::UnverifiedConflict(_)
        ));
        handle2.join().expect("server joined");
        let _ = fs::remove_dir_all(&dir2);
    }

    #[test]
    fn malformed_foreign_or_mismatched_records_are_conflicts_before_network() {
        let dir = temp_data_dir();
        fs::write(record_path(&dir), "not-json").expect("write");
        assert!(matches!(
            discover_local_service(&dir),
            LocalServiceProbe::UnverifiedConflict(_)
        ));

        let valid = serde_json::json!({
            "schema": 1,
            "kind": "myrm-service",
            "pid": 4321,
            "boot": 100.0,
            "started": 200.0,
            "host": "127.0.0.1",
            "port": 1,
            "data_dir": dir.to_string_lossy(),
            "instance_id": "abc123",
        });
        for (key, value) in [
            ("schema", serde_json::json!(2)),
            ("kind", serde_json::json!("other")),
            ("host", serde_json::json!("0.0.0.0")),
            ("port", serde_json::json!(0)),
            ("data_dir", serde_json::json!("/tmp/someone-else")),
            ("instance_id", serde_json::json!("")),
        ] {
            let mut mutated = valid.clone();
            mutated[key] = value;
            fs::write(record_path(&dir), mutated.to_string()).expect("write");
            assert!(
                matches!(
                    discover_local_service(&dir),
                    LocalServiceProbe::UnverifiedConflict(_)
                ),
                "key {key}"
            );
        }
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn state_tracks_pending_resolved_verified_and_conflict() {
        let state = LocalServiceState::pending();
        assert!(!state.is_resolved());
        assert_eq!(state.port(), None);

        state.resolve(LocalServiceProbe::UnverifiedConflict("boom".into()));
        assert!(state.is_resolved());
        assert_eq!(state.conflict_reason().as_deref(), Some("boom"));
        assert_eq!(state.get(), None);

        let info = LocalServiceInfo {
            host: "127.0.0.1".into(),
            port: 25808,
            pid: 42,
            instance_id: "id".into(),
        };
        let verified = LocalServiceState::verified(info.clone());
        assert_eq!(verified.get(), Some(info));
        assert_eq!(verified.port(), Some(25808));
        assert_eq!(verified.conflict_reason(), None);
    }
}
