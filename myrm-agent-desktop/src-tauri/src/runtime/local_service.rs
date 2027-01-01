//! Verified connection to a user-level managed local service.
//!
//! [INPUT]
//! - `{effective_data_dir}/service_owner.json` (POS: record published by the backend after locks and bind)
//! - loopback `GET /api/v1/health` JSON (`service_identity`, POS: live server proof matching the record)
//!
//! [OUTPUT]
//! - `LocalServiceInfo` / `LocalServiceState`: active verified service port and identity for this desktop session
//! - `discover_local_service`: reads the record and verifies it against the live server before any IPC trusts it
//!
//! [POS]
//! Independent local identity check for desktop/service coexistence. `remote_follow` only stores a boolean intent and
//! is never proof of service ownership; this module requires the loopback health payload to match the on-disk record
//! (instance id, pid, boot, started) and fails closed on malformed, stale or mismatched records.

use std::fs;
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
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
pub struct LocalServiceState {
    info: Mutex<Option<LocalServiceInfo>>,
}

impl LocalServiceState {
    pub fn new(info: Option<LocalServiceInfo>) -> Self {
        Self {
            info: Mutex::new(info),
        }
    }

    pub fn get(&self) -> Option<LocalServiceInfo> {
        self.info.lock().ok().and_then(|guard| guard.clone())
    }

    pub fn port(&self) -> Option<u16> {
        self.get().map(|info| info.port)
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

fn validate_record(raw: ServiceRecordFile, expected_data_dir: &Path) -> Option<ServiceRecord> {
    if raw.schema != 1 || raw.kind != "myrm-service" {
        return None;
    }
    if raw.pid == 0 || !raw.boot.is_finite() || raw.boot <= 0.0 {
        return None;
    }
    if !raw.started.is_finite() || raw.started <= 0.0 {
        return None;
    }
    if raw.host != "127.0.0.1" || raw.port == 0 || raw.instance_id.trim().is_empty() {
        return None;
    }
    if !same_dir(&raw.data_dir, expected_data_dir) {
        return None;
    }
    Some(ServiceRecord {
        pid: raw.pid,
        boot: raw.boot,
        started: raw.started,
        host: raw.host,
        port: raw.port,
        instance_id: raw.instance_id,
    })
}

fn load_service_record(data_dir: &Path) -> Option<ServiceRecord> {
    let path = record_path(data_dir);
    let metadata = fs::metadata(&path).ok()?;
    if !metadata.is_file() || metadata.len() > MAX_RECORD_BYTES {
        return None;
    }
    let text = fs::read_to_string(&path).ok()?;
    let parsed: ServiceRecordFile = serde_json::from_str(&text).ok()?;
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

/// Verify the on-disk record against the live loopback health payload; unverified services are refused.
pub fn discover_local_service(data_dir: &Path) -> Option<LocalServiceInfo> {
    let record = load_service_record(data_dir)?;
    let identity = fetch_service_identity(record.port)?;
    if !identity_matches(&record, &identity) {
        return None;
    }
    Some(LocalServiceInfo {
        host: record.host,
        port: record.port,
        pid: record.pid,
        instance_id: record.instance_id,
    })
}

pub fn current_local_service(app: &AppHandle) -> Option<LocalServiceInfo> {
    app.try_state::<LocalServiceState>()
        .and_then(|state| state.get())
}

pub fn current_local_service_port(app: &AppHandle) -> Option<u16> {
    app.try_state::<LocalServiceState>()
        .and_then(|state| state.port())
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
    fn verified_loopback_identity_is_accepted_and_mismatch_is_refused() {
        let dir = temp_data_dir();
        let identity = serde_json::json!({
            "instance_id": "abc123",
            "pid": 4321,
            "boot": 100.0,
            "started": 200.0,
        });
        let (port, handle) = serve_health(Some(identity));
        write_record(&dir, port, "abc123");
        let info = discover_local_service(&dir).expect("verified service");
        assert_eq!(info.port, port);
        assert_eq!(info.pid, 4321);
        assert_eq!(info.instance_id, "abc123");
        handle.join().expect("server joined");
        let _ = fs::remove_dir_all(&dir);

        let dir2 = temp_data_dir();
        let (port2, handle2) = serve_health(Some(serde_json::json!({
            "instance_id": "other",
            "pid": 4321,
            "boot": 100.0,
            "started": 200.0,
        })));
        write_record(&dir2, port2, "abc123");
        assert!(discover_local_service(&dir2).is_none());
        handle2.join().expect("server joined");
        let _ = fs::remove_dir_all(&dir2);
    }

    #[test]
    fn missing_identity_or_wrong_health_status_is_refused() {
        let dir = temp_data_dir();
        let (port, handle) = serve_health(None);
        write_record(&dir, port, "abc123");
        assert!(discover_local_service(&dir).is_none());
        handle.join().expect("server joined");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn malformed_foreign_or_mismatched_records_are_rejected_before_network() {
        let dir = temp_data_dir();
        fs::write(record_path(&dir), "not-json").expect("write");
        assert!(discover_local_service(&dir).is_none());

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
            assert!(discover_local_service(&dir).is_none(), "key {key}");
        }
        let _ = fs::remove_dir_all(&dir);
    }
}
