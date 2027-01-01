//! In-process static server for the Vite SPA build.
//!
//! [INPUT]
//! - `config::FrontendConfig` (POS: loopback host and fixed desktop port 13000)
//! - `MYRM_FRONTEND_DIST_DIR` or the bundled resource directory `frontend`
//! - `runtime::{is_port_in_use, diagnose_and_reclaim_port}` (POS: port conflict diagnosis)
//!
//! [OUTPUT]
//! - `StaticFrontend`: server task/shutdown state managed by Tauri
//! - `start_static_frontend` / `stop_static_frontend`
//!
//! [POS]
//! axum serves the Vite dist on 127.0.0.1:13000 with immutable hashed assets, no-cache index/service worker, and
//! SPA route fallback.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use axum::body::Body;
use axum::extract::State;
use axum::http::{header, Method, Request, StatusCode};
use axum::response::Response;
use axum::Router;
use percent_encoding::percent_decode_str;
use tauri::{AppHandle, Manager, State as TauriState};
use tokio::sync::oneshot;
use tokio_util::io::ReaderStream;

use crate::config::FrontendConfig;
use crate::runtime::local_service::LocalServiceState;
use crate::runtime::port::is_port_in_use;

#[cfg(test)]
use crate::runtime::local_service::{LocalServiceInfo, LocalServiceProbe};
use crate::runtime::survivor_diag::{diagnose_and_reclaim_port, SurvivorDiagResult};

const FRONTEND_DIST_ENV: &str = "MYRM_FRONTEND_DIST_DIR";
const IMMUTABLE_CACHE: &str = "public, max-age=31536000, immutable";
const NO_STORE_CACHE: &str = "no-cache, no-store, must-revalidate";
const STATIC_CACHE: &str = "public, max-age=3600";

#[derive(Default)]
pub struct StaticFrontend {
    handle: Mutex<Option<tokio::task::JoinHandle<()>>>,
    shutdown: Mutex<Option<oneshot::Sender<()>>>,
}

impl StaticFrontend {
    pub fn new() -> Self {
        Self::default()
    }
}

fn mime_type(path: &Path) -> &'static str {
    match path
        .extension()
        .and_then(|ext| ext.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
        .as_str()
    {
        "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" | "map" => "application/json",
        "webmanifest" => "application/manifest+json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "ico" => "image/x-icon",
        "woff2" => "font/woff2",
        "woff" => "font/woff",
        "txt" => "text/plain; charset=utf-8",
        "wasm" => "application/wasm",
        _ => "application/octet-stream",
    }
}

fn cache_control(relative: &str) -> &'static str {
    if relative.starts_with("assets/") {
        IMMUTABLE_CACHE
    } else if relative == "index.html" || relative == "sw.js" {
        NO_STORE_CACHE
    } else {
        STATIC_CACHE
    }
}

fn is_backend_reserved(path: &str) -> bool {
    const PREFIXES: &[&str] = &[
        "/api",
        "/webui",
        "/ws",
        "/v1",
        "/mem0",
        "/health",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/metrics",
        "/proxy",
    ];
    PREFIXES
        .iter()
        .any(|prefix| path == *prefix || path.starts_with(&format!("{prefix}/")))
}

async fn file_response(path: PathBuf, relative: &str, method: &Method) -> Response {
    let metadata = match tokio::fs::metadata(&path).await {
        Ok(meta) if meta.is_file() => meta,
        _ => return not_found(),
    };
    let file = match tokio::fs::File::open(&path).await {
        Ok(file) => file,
        Err(_) => return not_found(),
    };
    let stream = ReaderStream::new(file);
    let builder = Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, mime_type(&path))
        .header(header::CACHE_CONTROL, cache_control(relative))
        .header(header::CONTENT_LENGTH, metadata.len().to_string());
    if method == Method::HEAD {
        return builder.body(Body::empty()).unwrap_or_else(|_| not_found());
    }
    builder
        .body(Body::from_stream(stream))
        .unwrap_or_else(|_| not_found())
}

fn not_found() -> Response {
    Response::builder()
        .status(StatusCode::NOT_FOUND)
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from(r#"{"detail":"Not Found"}"#))
        .unwrap_or_else(|_| Response::new(Body::empty()))
}

#[derive(Clone)]
struct SpaState {
    root: Arc<PathBuf>,
    service_state: LocalServiceState,
}

fn inject_runtime_config(html: String, port: u16) -> String {
    let script = format!(
        "<script>window.MYRM_RUNTIME_CONFIG = Object.assign({{}}, window.MYRM_RUNTIME_CONFIG || {{}}, {{ tauriBackendPort: {port} }});</script>"
    );
    if let Some(index) = html.to_ascii_lowercase().find("</head>") {
        let mut injected = String::with_capacity(html.len() + script.len());
        injected.push_str(&html[..index]);
        injected.push_str(&script);
        injected.push_str(&html[index..]);
        return injected;
    }
    format!("{script}{html}")
}

async fn index_response(path: PathBuf, backend_port: Option<u16>, method: &Method) -> Response {
    let html = match tokio::fs::read_to_string(&path).await {
        Ok(html) => html,
        Err(_) => return not_found(),
    };
    let body = match backend_port {
        Some(port) => inject_runtime_config(html, port),
        None => html,
    };
    let bytes = body.into_bytes();
    let builder = Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "text/html; charset=utf-8")
        .header(header::CACHE_CONTROL, NO_STORE_CACHE)
        .header(header::CONTENT_LENGTH, bytes.len().to_string());
    if method == Method::HEAD {
        return builder.body(Body::empty()).unwrap_or_else(|_| not_found());
    }
    builder
        .body(Body::from(bytes))
        .unwrap_or_else(|_| not_found())
}

async fn serve_spa(State(state): State<SpaState>, req: Request<Body>) -> Response {
    let method = req.method().clone();
    if method != Method::GET && method != Method::HEAD {
        return not_found();
    }
    let raw_path = percent_decode_str(req.uri().path())
        .decode_utf8_lossy()
        .into_owned();
    if raw_path.contains('\0')
        || raw_path.split('/').any(|segment| segment == "..")
        || is_backend_reserved(&raw_path)
    {
        return not_found();
    }
    let relative = raw_path.trim_start_matches('/');
    if !relative.is_empty() {
        let candidate = state.root.join(relative);
        if !candidate.starts_with(state.root.as_ref()) {
            return not_found();
        }
        if tokio::fs::metadata(&candidate)
            .await
            .map(|meta| meta.is_file())
            .unwrap_or(false)
        {
            if relative == "index.html" {
                return index_response(candidate, state.service_state.port(), &method).await;
            }
            return file_response(candidate, relative, &method).await;
        }
        if Path::new(relative).extension().is_some() {
            return not_found();
        }
    }
    let index = state.root.join("index.html");
    if !tokio::fs::metadata(&index)
        .await
        .map(|meta| meta.is_file())
        .unwrap_or(false)
    {
        return not_found();
    }
    index_response(index, state.service_state.port(), &method).await
}

pub(crate) fn resolve_dist_dir(app: &AppHandle) -> Result<PathBuf, String> {
    let configured = std::env::var(FRONTEND_DIST_ENV)
        .ok()
        .filter(|value| !value.trim().is_empty());
    let candidate = if let Some(path) = configured {
        PathBuf::from(path)
    } else if cfg!(debug_assertions) {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../myrm-agent-frontend/dist")
    } else {
        app.path()
            .resolve("frontend", tauri::path::BaseDirectory::Resource)
            .map_err(|e| format!("Failed to resolve frontend resource directory: {e}"))?
    };
    if !candidate.join("index.html").is_file() {
        return Err(format!(
            "Frontend dist not found at {candidate:?}. Build it with: bun run build (myrm-agent-frontend)"
        ));
    }
    Ok(candidate)
}

pub async fn start_static_frontend(
    app: AppHandle,
    frontend: TauriState<'_, StaticFrontend>,
    config: FrontendConfig,
) -> Result<String, String> {
    {
        let guard = frontend.handle.lock().unwrap();
        if guard.is_some() {
            return Ok("Static frontend is already running".to_string());
        }
    }

    if is_port_in_use(&config.host, config.port) {
        match diagnose_and_reclaim_port(&config.host, config.port).await {
            SurvivorDiagResult::SelfSurvivorReclaimed { pid, process_name } => {
                println!("✅ Self survivor {process_name} (PID: {pid}) reclaimed, proceeding with static frontend");
            }
            SurvivorDiagResult::ManagedService { pid, process_name } => {
                return Err(format!(
                    "Port {}:{} is occupied by Myrm managed service {} (PID: {}); refusing to kill or take over.",
                    config.host, config.port, process_name, pid
                ));
            }
            SurvivorDiagResult::ForeignConflict { pid, process_name } => {
                return Err(format!(
                    "Port {}:{} is in use by foreign process {} (PID: {}). Please close it or change port in settings.",
                    config.host, config.port, process_name, pid
                ));
            }
            SurvivorDiagResult::UnknownConflict | SurvivorDiagResult::Clean => {
                if is_port_in_use(&config.host, config.port) {
                    return Err(format!(
                        "Port {}:{} is already in use. Please close the conflicting process or change the port in settings.",
                        config.host, config.port
                    ));
                }
            }
        }
    }

    let dist_dir = resolve_dist_dir(&app)?;
    let listener = tokio::net::TcpListener::bind((config.host.as_str(), config.port))
        .await
        .map_err(|e| {
            format!(
                "Failed to bind static frontend on {}:{}: {e}",
                config.host, config.port
            )
        })?;
    let service_state = app
        .try_state::<LocalServiceState>()
        .map(|service| service.inner().clone())
        .unwrap_or_default();
    let router = Router::new().fallback(serve_spa).with_state(SpaState {
        root: Arc::new(dist_dir),
        service_state,
    });
    let (shutdown_tx, shutdown_rx) = oneshot::channel::<()>();

    let handle = tokio::spawn(async move {
        let served = axum::serve(listener, router)
            .with_graceful_shutdown(async move {
                let _ = shutdown_rx.await;
            })
            .await;
        if let Err(error) = served {
            eprintln!("❌ Static frontend server stopped: {error}");
        }
    });

    *frontend.handle.lock().unwrap() = Some(handle);
    *frontend.shutdown.lock().unwrap() = Some(shutdown_tx);
    println!(
        "🌐 Static frontend serving on http://{}:{}",
        config.host, config.port
    );
    Ok("Static frontend started successfully".to_string())
}

pub fn stop_static_frontend(frontend: &StaticFrontend) {
    if let Some(sender) = frontend.shutdown.lock().unwrap().take() {
        let _ = sender.send(());
    }
    if let Some(handle) = frontend.handle.lock().unwrap().take() {
        handle.abort();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::body::to_bytes;
    use std::sync::atomic::{AtomicUsize, Ordering};

    static NEXT_ROOT: AtomicUsize = AtomicUsize::new(0);

    fn temp_dist() -> PathBuf {
        let id = NEXT_ROOT.fetch_add(1, Ordering::SeqCst);
        let root =
            std::env::temp_dir().join(format!("myrm-static-server-{}-{id}", std::process::id()));
        std::fs::create_dir_all(root.join("assets")).unwrap();
        std::fs::write(
            root.join("index.html"),
            "<!doctype html><html><head><title>spa</title></head><body></body></html>",
        )
        .unwrap();
        std::fs::write(root.join("assets/app-123.js"), "console.log(1)").unwrap();
        std::fs::write(
            root.join("sw.js"),
            "self.addEventListener('push', () => {})",
        )
        .unwrap();
        root
    }

    fn state_for(root: Arc<PathBuf>, backend_port: Option<u16>) -> SpaState {
        let service_state = match backend_port {
            Some(port) => LocalServiceState::verified(LocalServiceInfo {
                host: "127.0.0.1".to_string(),
                port,
                pid: 42,
                instance_id: "test".to_string(),
            }),
            None => LocalServiceState::resolved(LocalServiceProbe::None),
        };
        SpaState {
            root,
            service_state,
        }
    }

    fn get(state: &SpaState, path: &str) -> Response {
        let request = Request::builder()
            .uri(path)
            .header(header::ACCEPT, "text/html")
            .body(Body::empty())
            .unwrap();
        tauri::async_runtime::block_on(serve_spa(State(state.clone()), request))
    }

    fn body_text(response: Response) -> String {
        let bytes =
            tauri::async_runtime::block_on(to_bytes(response.into_body(), usize::MAX)).unwrap();
        String::from_utf8(bytes.to_vec()).unwrap()
    }

    #[test]
    fn maps_content_types_and_cache_policy() {
        assert_eq!(
            mime_type(Path::new("index.html")),
            "text/html; charset=utf-8"
        );
        assert_eq!(
            mime_type(Path::new("assets/app.js")),
            "text/javascript; charset=utf-8"
        );
        assert_eq!(
            mime_type(Path::new("manifest.webmanifest")),
            "application/manifest+json"
        );
        assert_eq!(cache_control("assets/app-123.js"), IMMUTABLE_CACHE);
        assert_eq!(cache_control("index.html"), NO_STORE_CACHE);
        assert_eq!(cache_control("sw.js"), NO_STORE_CACHE);
        assert_eq!(cache_control("favicon.ico"), STATIC_CACHE);
    }

    #[test]
    fn reserved_namespaces_never_fall_back_to_the_spa() {
        for path in [
            "/api",
            "/api/v1/chats",
            "/webui/auth/login",
            "/ws/voice",
            "/v1/models",
            "/mem0/v3/memories/",
            "/docs",
            "/metrics",
        ] {
            assert!(is_backend_reserved(path), "{path}");
        }
        assert!(!is_backend_reserved("/apps/art-1/"));
        assert!(!is_backend_reserved("/settings/account"));
        assert!(!is_backend_reserved("/assets/app-123.js"));
    }

    #[test]
    fn serves_index_for_client_routes_and_assets_with_cache_headers() {
        let state = state_for(Arc::new(temp_dist()), None);
        let root_index = get(&state, "/");
        assert_eq!(root_index.status(), StatusCode::OK);
        assert_eq!(
            root_index.headers().get(header::CACHE_CONTROL).unwrap(),
            NO_STORE_CACHE
        );
        assert!(body_text(root_index).contains("<title>spa</title>"));

        let route = get(&state, "/settings/account");
        assert_eq!(route.status(), StatusCode::OK);
        assert!(body_text(route).contains("<title>spa</title>"));

        let asset = get(&state, "/assets/app-123.js");
        assert_eq!(asset.status(), StatusCode::OK);
        assert_eq!(
            asset.headers().get(header::CACHE_CONTROL).unwrap(),
            IMMUTABLE_CACHE
        );
        assert_eq!(body_text(asset), "console.log(1)");
    }

    #[test]
    fn verified_service_port_is_injected_into_spa_index_only() {
        let state = state_for(Arc::new(temp_dist()), Some(25808));
        let index = get(&state, "/");
        let html = body_text(index);
        assert!(html.contains("tauriBackendPort: 25808"));
        assert!(html.find("tauriBackendPort").unwrap() < html.find("</head>").unwrap());
        let asset = get(&state, "/assets/app-123.js");
        assert_eq!(body_text(asset), "console.log(1)");
    }

    #[test]
    fn shared_service_state_is_read_dynamically_after_probe_resolves() {
        let state = SpaState {
            root: Arc::new(temp_dist()),
            service_state: LocalServiceState::pending(),
        };
        assert!(!body_text(get(&state, "/")).contains("tauriBackendPort"));
        state
            .service_state
            .resolve(LocalServiceProbe::Verified(LocalServiceInfo {
                host: "127.0.0.1".to_string(),
                port: 25808,
                pid: 42,
                instance_id: "late".to_string(),
            }));
        assert!(body_text(get(&state, "/")).contains("tauriBackendPort: 25808"));
    }

    #[test]
    fn missing_extension_files_reserved_paths_and_traversal_return_json_404() {
        let state = state_for(Arc::new(temp_dist()), None);
        for path in [
            "/assets/missing.js",
            "/api/v1/missing",
            "/webui/missing",
            "/assets/%2e%2e/%2e%2e/index.html",
        ] {
            let response = get(&state, path);
            assert_eq!(response.status(), StatusCode::NOT_FOUND, "{path}");
            assert_eq!(
                response.headers().get(header::CONTENT_TYPE).unwrap(),
                "application/json"
            );
            assert!(!body_text(response).contains("<title>spa</title>"));
        }
    }
}
