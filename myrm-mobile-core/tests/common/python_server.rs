//! Starts the real Python server E2EE middleware on loopback for cross-language interop tests.

use std::io::{BufRead, BufReader};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

static NEXT_ID: AtomicU64 = AtomicU64::new(1);

pub struct PythonServer {
    child: Child,
    pub base_url: String,
    pub desktop_public_key_b64: String,
    pub data_dir: PathBuf,
}

impl PythonServer {
    pub fn start() -> Self {
        let python = resolve_python();
        let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let script = manifest_dir.join("tests/support/e2ee_interop_server.py");
        let server_root = manifest_dir
            .parent()
            .expect("crate sits in repo")
            .join("myrm-agent-server");
        let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        let data_dir = std::env::temp_dir().join(format!(
            "myrm-mobile-core-interop-{}-{id}",
            std::process::id()
        ));
        std::fs::create_dir_all(&data_dir).expect("create temp data dir");
        let port = free_port();
        let mut child = Command::new(&python)
            .arg(&script)
            .arg("--port")
            .arg(port.to_string())
            .arg("--server-root")
            .arg(&server_root)
            .arg("--data-dir")
            .arg(&data_dir)
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .unwrap_or_else(|err| panic!("spawn python interop server with {python:?}: {err}"));
        let stdout = child.stdout.take().expect("server stdout piped");
        let mut reader = BufReader::new(stdout);
        let mut line = String::new();
        let read = reader.read_line(&mut line).unwrap_or(0);
        if read == 0 {
            let status = child.wait().ok();
            let _ = std::fs::remove_dir_all(&data_dir);
            panic!("python interop server exited before READY (status {status:?}); is MYRM_MOBILE_PYTHON set?");
        }
        let ready = line.trim();
        let key = ready
            .strip_prefix("READY ")
            .unwrap_or_else(|| panic!("unexpected python interop server banner: {ready:?}"))
            .trim()
            .to_string();
        let base_url = format!("http://127.0.0.1:{port}");
        wait_for_port(port);
        Self {
            child,
            base_url,
            desktop_public_key_b64: key,
            data_dir,
        }
    }

    pub fn url(&self, path: &str) -> String {
        format!("{}{}", self.base_url, path)
    }
}

impl Drop for PythonServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = std::fs::remove_dir_all(&self.data_dir);
    }
}

fn free_port() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind ephemeral port");
    listener.local_addr().expect("local address").port()
}

fn wait_for_port(port: u16) {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        if TcpStream::connect(("127.0.0.1", port)).is_ok() {
            return;
        }
        if Instant::now() >= deadline {
            panic!("python interop server did not listen on port {port}");
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

fn resolve_python() -> String {
    if let Ok(explicit) = std::env::var("MYRM_MOBILE_PYTHON") {
        if !explicit.trim().is_empty() {
            verify_python(&explicit);
            return explicit;
        }
    }
    let repo_root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("crate sits in repo")
        .to_path_buf();
    let candidates = [
        repo_root.join("myrm-agent-server/.venv/bin/python"),
        repo_root.join(".venv/bin/python"),
        PathBuf::from("python3"),
    ];
    for candidate in candidates {
        let text = candidate.to_string_lossy().to_string();
        if (candidate.is_absolute() && !candidate.is_file()) || verify_python_quiet(&text).is_err()
        {
            continue;
        }
        return text;
    }
    panic!(
        "No Python interpreter with fastapi, uvicorn, pydantic_settings, cryptography and nacl is available. \
         Set MYRM_MOBILE_PYTHON to myrm-agent-server/.venv/bin/python (or install those packages)."
    );
}

fn verify_python(python: &str) {
    if let Err(stderr) = verify_python_quiet(python) {
        panic!("MYRM_MOBILE_PYTHON={python} cannot import required modules:\n{stderr}");
    }
}

fn verify_python_quiet(python: &str) -> Result<(), String> {
    let output = Command::new(python)
        .args([
            "-c",
            "import fastapi, uvicorn, pydantic_settings, cryptography, nacl",
        ])
        .output()
        .map_err(|err| err.to_string())?;
    if output.status.success() {
        Ok(())
    } else {
        Err(String::from_utf8_lossy(&output.stderr).to_string())
    }
}
