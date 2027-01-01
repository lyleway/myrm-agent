//! Python 后端 Sidecar 进程管理（开发态解释器 / 生产态 PyInstaller 二进制）
//!
//! [INPUT]
//! - config::BackendConfig, ConfigManager (POS: 桌面端系统配置与后端绑定端口)
//! - runtime::port::is_port_in_use (POS: 启动前端口冲突检测)
//! - runtime::python_backend_stop::graceful_stop_backend (POS: 后端优雅停机序列层)
//! - runtime::sidecar_path::{bundled_executable, sidecar_workdir} (POS: release sidecar 可执行文件与工作目录定位)
//!
//! [OUTPUT]
//! - start_backend / stop_backend / check_backend_health IPC
//! - PythonBackend: Sidecar 子进程句柄
//!
//! [POS]
//! Desktop 模式 Python 后端生命周期。dev 走 venv `run.py`（工作目录为 server 根）；release 走 bundled sidecar
//! 目录树里的可执行文件（工作目录为应用私有的可写目录，不继承外壳的启动目录），
//! 启动后最多 `BACKEND_STARTUP_TIMEOUT` 轮询 `/health`；超时则终止子进程并返回 `Err`。
//! 向 sidecar 注入帷幕状态桥 `MYRM_CURTAIN_STATE_FILE`、离席 runtime 桥 `MYRM_DESKTOP_RUNTIME_FILE`、
//! 壳进程身份 `MYRM_SHELL_PID` 与 spawn-time `MYRM_LOCKED_USE_ENABLED`（server 运行时以 runtime 文件为准）。

use std::process::{Child, Command};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use tauri::{AppHandle, Manager, State};

use crate::config::{BackendConfig, ConfigManager, FrontendConfig};
use uuid::Uuid;

use crate::runtime::port::is_port_in_use;
use crate::runtime::python_backend_stop::graceful_stop_backend;
use crate::runtime::setup_token::SetupTokenState;
use crate::runtime::sidecar_path::{bundled_executable, sidecar_workdir};
use crate::runtime::survivor_diag::{diagnose_and_reclaim_port, SurvivorDiagResult};
use crate::runtime::TOXIC_ENV_VARS;
use crate::utils::process_tree::kill_process_tree;

/// Budget for a cold sidecar to answer `/health` after spawn. A cold start measures 20 s on a
/// warm machine and over 45 s on a heavily loaded one, so the budget leaves wide headroom.
/// The frontend readiness gate (`DESKTOP_BACKEND_HEALTH_MAX_ATTEMPTS`) must outlast it;
/// `scripts/ci/verify-launch-contract.sh` enforces that.
const BACKEND_STARTUP_TIMEOUT: Duration = Duration::from_secs(120);

pub struct PythonBackend {
    pub process: Arc<Mutex<Option<Child>>>,
}

impl PythonBackend {
    pub fn new() -> Self {
        Self {
            process: Arc::new(Mutex::new(None)),
        }
    }
}

/// 启动 Python 后端 Sidecar（使用默认配置）
#[tauri::command]
pub async fn start_backend(
    app: AppHandle,
    backend: State<'_, PythonBackend>,
) -> Result<String, String> {
    let config_manager = ConfigManager::new(&app)?;
    let system_config = config_manager.load();
    let backend_config = BackendConfig::from_system_config(&system_config);
    let port = backend_config.port;

    let result = start_backend_with_config(app.clone(), backend, backend_config).await?;
    // Command-layer starts own their monitors: retry paths (recovery guide)
    // reach the backend only through this command, so without this spawn
    // the backend would run unwatched until the next app restart.
    if crate::runtime::local_service::current_local_service(&app).is_none() {
        crate::runtime::spawn_backend_monitors(&app, port);
    }
    Ok(result)
}

/// 启动 Python 后端 Sidecar（使用指定配置）
pub async fn start_backend_with_config(
    app: AppHandle,
    backend: State<'_, PythonBackend>,
    config: BackendConfig,
) -> Result<String, String> {
    println!("🚀 Starting Python backend with config: {:?}", config);

    {
        let process_guard = backend.process.lock().unwrap();
        if process_guard.is_some() {
            return Ok("Backend is already running".to_string());
        }
    }

    if let Some(reason) = crate::runtime::local_service::current_local_service_conflict(&app) {
        return Err(format!(
            "A local Myrm service identity exists but could not be verified ({reason}); refusing to start a desktop backend"
        ));
    }
    if let Some(service) = crate::runtime::local_service::current_local_service(&app) {
        return match check_health_with_port(service.port).await {
            Ok(true) => Ok(format!(
                "Connected to managed local service on port {}",
                service.port
            )),
            _ => Err(format!(
                "Managed Myrm service is configured on port {} but is not answering; run: myrm service restart",
                service.port
            )),
        };
    }

    if is_port_in_use(&config.host, config.port) {
        println!(
            "⚠️  Port {}:{} in use, diagnosing potential survivor processes...",
            config.host, config.port
        );
        match diagnose_and_reclaim_port(&config.host, config.port).await {
            SurvivorDiagResult::SelfSurvivorReclaimed { pid, process_name } => {
                println!(
                    "✅ Self survivor {} (PID: {}) reclaimed, proceeding with startup",
                    process_name, pid
                );
            }
            SurvivorDiagResult::ManagedService { pid, process_name } => {
                return Err(format!(
                    "Port {}:{} is occupied by a Myrm managed service {} (PID: {}); refusing to kill or take over. Stop it with: myrm service stop",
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

    let is_dev = cfg!(debug_assertions);

    let mut cmd = if is_dev {
        println!("🔧 Development mode: Using Python interpreter");

        let tauri_dir = std::env::var("CARGO_MANIFEST_DIR").unwrap_or_else(|_| ".".to_string());
        let project_root = std::path::Path::new(&tauri_dir)
            .parent()
            .and_then(|p| p.parent())
            .ok_or("Failed to get project root")?;
        let server_root = project_root.join("myrm-agent-server");
        let run_script = server_root.join("run.py");

        if !run_script.exists() {
            return Err(format!(
                "run.py not found at: {:?}\nProject root: {:?}\nTauri dir: {}",
                run_script, project_root, tauri_dir
            ));
        }

        println!("📜 Python script: {:?}", run_script);
        println!("📂 Server root: {:?}", server_root);

        let venv_python = if cfg!(target_os = "windows") {
            server_root.join(".venv").join("Scripts").join("python.exe")
        } else {
            server_root.join(".venv").join("bin").join("python")
        };

        let python_exe = if venv_python.exists() {
            println!("✅ Using virtual environment Python: {:?}", venv_python);
            venv_python
        } else {
            println!("⚠️  Virtual environment not found, using system Python");
            std::path::PathBuf::from(if cfg!(target_os = "windows") {
                "python.exe"
            } else {
                "python3"
            })
        };

        let mut cmd = Command::new(python_exe);
        cmd.arg(run_script).current_dir(&server_root);
        cmd
    } else {
        let launch_binary = bundled_executable(&app)?;
        let workdir = sidecar_workdir(&app)?;
        println!(
            "📦 Production mode: launching bundled sidecar {:?} in {:?}",
            launch_binary, workdir
        );

        let mut cmd = Command::new(launch_binary);
        cmd.current_dir(workdir);
        cmd
    };

    for var in TOXIC_ENV_VARS {
        cmd.env_remove(var);
    }

    let locked_use_enabled = app
        .try_state::<ConfigManager>()
        .map(|manager| manager.load().locked_use_enabled)
        .unwrap_or(false);
    crate::commands::desktop_runtime_state::sync_locked_use_enabled(&app, locked_use_enabled)?;

    cmd.env("DEPLOY_MODE", "local")
        .env("PORT", config.port.to_string())
        .env("HOST", &config.host);

    // 帷幕状态桥：server 无人值守 watcher 与 Tauri 帷幕状态机共享的文件路径。
    if let Ok(data_dir) = app.path().app_data_dir() {
        cmd.env(
            "MYRM_CURTAIN_STATE_FILE",
            data_dir.join(crate::commands::privacy_curtain_state::CURTAIN_STATE_FILE),
        );
        cmd.env(
            crate::commands::desktop_runtime_state::DESKTOP_RUNTIME_FILE_ENV,
            data_dir.join(crate::commands::desktop_runtime_state::RUNTIME_STATE_FILE),
        );
    }

    // 壳进程身份：server 凭此判定帷幕是否仍有主（壳崩溃后状态文件的 active 不会再被更新）。
    // 显式传递而不让 server 用 getppid 推断：父进程是谁取决于 sidecar 的拉起方式，壳身份不该随之变化。
    cmd.env("MYRM_SHELL_PID", std::process::id().to_string());

    // Locked Use 能力开关传递（server 侧代解锁授权判定，与帷幕开关注册同源）。
    cmd.env("MYRM_LOCKED_USE_ENABLED", locked_use_enabled.to_string());

    // The WebView is served from its own loopback port. Pass it so the sidecar derives
    // the CORS allowlist from the port the user actually runs; direct (non-proxied)
    // calls such as the notification SSE stream then stay reachable when the port changes.
    let frontend_port = app
        .try_state::<ConfigManager>()
        .map(|manager| FrontendConfig::from_system_config(&manager.load()).port)
        .unwrap_or(crate::config::DESKTOP_FRONTEND_PORT);
    cmd.env("MYRM_DESKTOP_FRONTEND_PORT", frontend_port.to_string());

    // Python hosts the SPA on its own port too: LAN, tunnel and relay browsers reach the sidecar directly,
    // while the desktop WebView keeps loading the loopback Rust static server at :13000.
    if let Ok(dist_dir) = crate::runtime::static_server::resolve_dist_dir(&app) {
        cmd.env("MYRM_FRONTEND_DIST_DIR", dist_dir);
    }

    if let Some(ref data_dir) = config.custom_data_dir {
        cmd.env("MYRM_DATA_DIR", data_dir);
        println!("📂 Custom data dir: {}", data_dir);
    }

    if config.webui_mode {
        cmd.env("WEBUI_MODE", "true");
        if config.remote_mode {
            cmd.env("WEBUI_REMOTE_MODE", "true");

            let setup_token = Uuid::new_v4().to_string();
            cmd.env("WEBUI_SETUP_TOKEN", &setup_token);

            if let Some(state) = app.try_state::<SetupTokenState>() {
                if let Ok(mut guard) = state.token.lock() {
                    *guard = Some(setup_token.clone());
                }
            }

            println!("🌐 WebUI Remote mode: {}:{}", config.host, config.port);
            println!("🔑 Setup token generated for first-time admin setup");
        } else {
            cmd.env("WEBUI_REMOTE_MODE", "false");
            println!("🔒 WebUI Local mode: {}:{}", config.host, config.port);
        }
    } else {
        println!("🖥️  Desktop mode: {}:{}", config.host, config.port);
    }

    super::suppress_console_window(&mut cmd);
    let child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start backend: {}", e))?;

    let child_pid = child.id();
    crate::runtime::child_reaper::record_child(&app, "backend", child_pid);
    if let Some(registry) = app.try_state::<crate::runtime::ProcessRegistry>() {
        registry
            .register_spawn(
                "sidecar:backend",
                crate::runtime::ProcessRole::Backend,
                Some(child_pid),
            )
            .await;
    }

    {
        let mut process_guard = backend.process.lock().unwrap();
        *process_guard = Some(child);
    }

    println!("✅ Backend process started (PID: {})", child_pid);

    // 立即首探 + 快速递增轮询（50ms 起步，最大 250ms），一旦端口监听并在几毫秒内健康即刻返回，消除无谓等待
    let deadline = std::time::Instant::now() + BACKEND_STARTUP_TIMEOUT;
    let mut poll_interval = Duration::from_millis(50);
    let mut attempts = 0;
    while std::time::Instant::now() < deadline {
        attempts += 1;
        match check_health_with_port(config.port).await {
            Ok(true) => {
                println!("✅ Backend is healthy after {} attempts", attempts);
                return Ok("Backend started and healthy".to_string());
            }
            _ => {
                // 子进程已退出（端口冲突、数据目录交接失败等）时立刻失败，不要把用户晾在
                // 整个启动预算的「启动中」骨架屏上；真正的退出原因由子进程自身日志给出。
                let child_exited = {
                    let mut guard = backend.process.lock().unwrap();
                    match guard.as_mut() {
                        Some(child) => matches!(child.try_wait(), Ok(Some(_))),
                        None => true,
                    }
                };
                if child_exited {
                    return Err(format!(
                        "Backend exited during startup on port {}; see the backend log for the reason \
                         (port in use or data directory held by another instance).",
                        config.port
                    ));
                }
                tokio::time::sleep(poll_interval).await;
                if poll_interval < Duration::from_millis(250) {
                    poll_interval += Duration::from_millis(25);
                }
            }
        }
    }

    {
        let mut process_guard = backend.process.lock().unwrap();
        if let Some(mut child) = process_guard.take() {
            let pid = child.id();
            kill_process_tree(pid);
            let _ = child.kill();
        }
    }

    Err(format!(
        "Backend health check timed out after {}s. Restart MyrmAgent or check whether port {} is available.",
        BACKEND_STARTUP_TIMEOUT.as_secs(),
        config.port
    ))
}

async fn check_health_with_port(port: u16) -> Result<bool, String> {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(2))
        .build()
        .map_err(|e| format!("Failed to create HTTP client: {}", e))?;

    let url = format!("http://127.0.0.1:{}/health", port);
    match client.get(&url).send().await {
        Ok(response) => {
            if response.status().is_success() {
                Ok(true)
            } else {
                Err(format!(
                    "Health check failed with status: {}",
                    response.status()
                ))
            }
        }
        Err(e) => Err(format!("Health check request failed: {}", e)),
    }
}

#[tauri::command]
pub async fn stop_backend(
    app: AppHandle,
    backend: State<'_, PythonBackend>,
) -> Result<String, String> {
    graceful_stop_backend(&app, &backend).await
}

#[tauri::command]
pub async fn check_backend_health(app: AppHandle) -> Result<bool, String> {
    if let Some(port) = crate::runtime::local_service::current_local_service_port(&app) {
        return check_health_with_port(port).await;
    }
    let config_manager = ConfigManager::new(&app)?;
    let system_config = config_manager.load();
    let port = BackendConfig::from_system_config(&system_config).port;
    check_health_with_port(port).await
}

#[tauri::command]
pub async fn get_backend_status(
    app: AppHandle,
    backend: State<'_, PythonBackend>,
) -> Result<String, String> {
    if let Some(service) = crate::runtime::local_service::current_local_service(&app) {
        let healthy = check_health_with_port(service.port).await.unwrap_or(false);
        return Ok(if healthy { "running" } else { "stopped" }.to_string());
    }
    let mut process_guard = backend.process.lock().unwrap();
    let running = match process_guard.as_mut() {
        None => false,
        Some(child) => !matches!(child.try_wait(), Ok(Some(_))),
    };
    if !running {
        *process_guard = None;
    }
    Ok(if running { "running" } else { "stopped" }.to_string())
}
