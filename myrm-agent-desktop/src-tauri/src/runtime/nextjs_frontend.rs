//! Next.js Standalone 前端进程管理（Tauri 桌面始终自启）
//!
//! [INPUT]
//! - config::FrontendConfig (POS: webui_port 与 standalone 资源路径)
//! - runtime::node_runtime::bundled_node (POS: 运行 standalone 的随包 Node)
//! - runtime::port::is_port_in_use (POS: 启动前端端口冲突检测)
//! - runtime::is_non_empty_file (POS: 随产物交付的前门钩子是否可用)
//! - runtime::TOXIC_ENV_VARS (POS: 子进程环境清洗)
//!
//! [OUTPUT]
//! - NextJSFrontend: start/stop Standalone Server 子进程
//!
//! [POS]
//! Tauri 启动时 Next.js Standalone 进程生命周期管理（始终自启，与 enable_webui_mode 无关）。
//! 前端以 `--require` 预加载前门钩子启动：钩子把 TCP 对端写进 `X-Forwarded-For`，后端据此分清局域网设备与外网访客，
//! 产物里没有钩子就拒绝启动，而不是让后端读到访客自填的地址。

use std::path::Path;
use std::process::{Child, Command};
use std::sync::{Arc, Mutex};

use tauri::{AppHandle, Manager, State};

use crate::config::FrontendConfig;
use crate::runtime::node_runtime::bundled_node;
use crate::runtime::is_non_empty_file;
use crate::runtime::port::is_port_in_use;
use crate::runtime::survivor_diag::{diagnose_and_reclaim_port, SurvivorDiagResult};
use crate::runtime::TOXIC_ENV_VARS;
use crate::utils::process_tree::kill_process_tree;

/// 前门钩子在 standalone 目录里的相对路径；由 `next.config.ts#outputFileTracingIncludes` 放进产物，
/// 与 Python 启动器、前端配置的引用由 `tests/architecture/test_front_door_peer_hook.py` 守在一起。
const FRONT_DOOR_PEER_HOOK: &str = "scripts/front-door-peer-hook.cjs";

pub struct NextJSFrontend {
    pub process: Arc<Mutex<Option<Child>>>,
}

impl NextJSFrontend {
    pub fn new() -> Self {
        Self {
            process: Arc::new(Mutex::new(None)),
        }
    }
}

fn patch_standalone_rewrites(nextjs_dir: &std::path::Path, api_port: u16) {
    let re = match regex::Regex::new(r"http://(?:127\.0\.0\.1|localhost):\d+") {
        Ok(r) => r,
        Err(_) => return,
    };
    let target_replacement = format!("http://127.0.0.1:{}", api_port);
    for file_name in [
        ".next/routes-manifest.json",
        ".next/required-server-files.json",
        "server.js",
    ] {
        let path = nextjs_dir.join(file_name);
        if let Ok(content) = std::fs::read_to_string(&path) {
            let replaced = re.replace_all(&content, target_replacement.as_str());
            if replaced != content {
                let _ = std::fs::write(&path, replaced.as_ref());
                println!("🔗 Patched {} proxy to port {}", file_name, api_port);
            }
        }
    }
}

/// `node --require` 预加载前门钩子的操作数；产物里缺钩子（或是 0 字节占位）时返回带重建指引的错误。
///
/// 用 `./` 相对路径：子进程的工作目录就是 standalone 目录，钩子路径因此与资源目录的绝对路径写法无关；
/// 不带 `./` 的相对路径会被 Node 当成模块名，找不到而启动失败。
fn front_door_hook_arg(nextjs_dir: &Path) -> Result<String, String> {
    let hook = nextjs_dir.join(FRONT_DOOR_PEER_HOOK);
    if is_non_empty_file(&hook) {
        Ok(format!("./{FRONT_DOOR_PEER_HOOK}"))
    } else {
        Err(format!(
            "Front door hook is missing or empty at {hook:?}. \
             Rebuild the frontend: cd myrm-agent-frontend && bun run build:tauri"
        ))
    }
}

pub async fn start_frontend(
    app: AppHandle,
    frontend: State<'_, NextJSFrontend>,
    config: FrontendConfig,
) -> Result<String, String> {
    println!("🚀 Starting Next.js frontend with config: {:?}", config);

    {
        let process_guard = frontend.process.lock().unwrap();
        if process_guard.is_some() {
            return Ok("Frontend is already running".to_string());
        }
    }

    if is_port_in_use(&config.host, config.port) {
        println!(
            "⚠️  Port {}:{} in use, diagnosing potential survivor processes...",
            config.host, config.port
        );
        match diagnose_and_reclaim_port(&config.host, config.port).await {
            SurvivorDiagResult::SelfSurvivorReclaimed { pid, process_name } => {
                println!(
                    "✅ Self survivor {} (PID: {}) reclaimed, proceeding with frontend startup",
                    process_name, pid
                );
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

    let nextjs_dir = if is_dev {
        let tauri_dir = std::env::var("CARGO_MANIFEST_DIR").unwrap_or_else(|_| ".".to_string());
        let project_root = std::path::Path::new(&tauri_dir)
            .parent()
            .and_then(|p| p.parent())
            .ok_or("Failed to get project root")?;
        project_root.join("myrm-agent-frontend/.next/standalone/myrm-agent-frontend")
    } else {
        app.path()
            .resolve("frontend", tauri::path::BaseDirectory::Resource)
            .map_err(|e| format!("Failed to resolve frontend path: {}", e))?
    };

    if !nextjs_dir.exists() {
        return Err(format!(
            "Next.js standalone directory not found at: {:?}",
            nextjs_dir
        ));
    }

    println!("📂 Next.js dir: {:?}", nextjs_dir);

    let peer_hook = front_door_hook_arg(&nextjs_dir)?;

    // 确保 Next.js Standalone 内部的 API 代理目标端口与当前后端一致（自愈补丁）
    patch_standalone_rewrites(&nextjs_dir, config.api_port);

    let node = bundled_node()?;
    println!("📦 Node.js runtime: {node:?}");

    let mut cmd = Command::new(&node);

    for var in TOXIC_ENV_VARS {
        cmd.env_remove(var);
    }

    cmd.args(["--require", peer_hook.as_str(), "server.js"])
        .current_dir(&nextjs_dir)
        .env("PORT", config.port.to_string())
        .env("HOSTNAME", &config.host)
        .env("API_PORT", config.api_port.to_string());

    println!("🌐 Frontend will listen on {}:{}", config.host, config.port);
    println!("🔗 API proxy to localhost:{}", config.api_port);

    super::suppress_console_window(&mut cmd);
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to start frontend: {}", e))?;

    let child_pid = child.id();
    crate::runtime::child_reaper::record_child(&app, "frontend", child_pid);

    // 只有「我们自己的子进程真的在服务」才算前端就绪：端口可能在我们 spawn 的瞬间被
    // 别的进程抢走（bind 探测有竞态窗口），此时 HTTP 探测会命中别人的服务，
    // 页面就会加载出与本应用不匹配的残缺界面。
    let ready = wait_for_http_ready(&config.host, config.port, &mut child, 45).await;
    if let Err(e) = ready {
        let _ = child.kill();
        return Err(e);
    }

    if let Some(registry) = app.try_state::<crate::runtime::ProcessRegistry>() {
        registry
            .register_spawn(
                "sidecar:frontend",
                crate::runtime::ProcessRole::Frontend,
                Some(child_pid),
            )
            .await;
    }

    {
        let mut process_guard = frontend.process.lock().unwrap();
        *process_guard = Some(child);
    }

    println!("✅ Frontend process started (PID: {})", child_pid);

    Ok("Frontend started successfully".to_string())
}

pub fn stop_frontend(
    app: AppHandle,
    frontend: State<'_, NextJSFrontend>,
) -> Result<String, String> {
    println!("Stopping Next.js frontend...");

    if let Some(registry) = app.try_state::<crate::runtime::ProcessRegistry>() {
        let reg = registry.inner().clone();
        tauri::async_runtime::spawn(async move {
            reg.mark_stopped("sidecar:frontend", Some(0)).await;
        });
    }

    let mut process_guard = frontend.process.lock().unwrap();

    if let Some(mut child) = process_guard.take() {
        let pid = child.id();
        kill_process_tree(pid);
        match child.kill() {
            Ok(_) => {
                println!("Frontend process tree killed (root PID: {})", pid);
                Ok("Frontend stopped successfully".to_string())
            }
            Err(e) => Err(format!("Failed to stop frontend: {}", e)),
        }
    } else {
        Ok("Frontend is not running".to_string())
    }
}

/// 等待我们自己拉起的 Next standalone 真正开始服务 HTTP。
///
/// 返回 Err 表示：子进程已退出，或超时仍未就绪——两种情况都不能让主窗口导航过去。
async fn wait_for_http_ready(
    host: &str,
    port: u16,
    child: &mut std::process::Child,
    timeout_sec: u64,
) -> Result<(), String> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(2))
        .build()
        .map_err(|e| format!("Failed to build frontend health client: {}", e))?;
    let url = format!("http://{}:{}/", host, port);
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(timeout_sec);
    loop {
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!(
                "Frontend process exited before serving (status: {}). Another service may own port {}.",
                status,
                port
            ));
        }
        if client
            .get(&url)
            .send()
            .await
            .map(|r| r.status().is_success())
            .unwrap_or(false)
        {
            return Ok(());
        }
        if std::time::Instant::now() >= deadline {
            return Err(format!(
                "Frontend did not become ready on {}:{} within {}s.",
                host, port, timeout_sec
            ));
        }
        tokio::time::sleep(std::time::Duration::from_millis(300)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write_hook(dir: &Path, body: &[u8]) {
        let hook = dir.join(FRONT_DOOR_PEER_HOOK);
        std::fs::create_dir_all(hook.parent().expect("hook has a parent")).expect("create scripts dir");
        std::fs::write(hook, body).expect("write hook");
    }

    #[test]
    fn preloads_the_hook_the_artifact_ships_by_a_path_node_reads_as_a_file() {
        let dir = tempfile::tempdir().expect("create temp dir");
        write_hook(dir.path(), b"'use strict';");

        assert_eq!(
            front_door_hook_arg(dir.path()),
            Ok("./scripts/front-door-peer-hook.cjs".to_string())
        );
    }

    #[test]
    fn refuses_to_start_without_the_hook_and_says_how_to_rebuild() {
        let dir = tempfile::tempdir().expect("create temp dir");

        let err = front_door_hook_arg(dir.path()).expect_err("an artifact without the hook is incomplete");
        assert!(err.contains("Front door hook is missing"), "unexpected error: {err}");
        assert!(err.contains("bun run build:tauri"), "error must say how to rebuild: {err}");
    }

    #[test]
    fn refuses_a_zero_byte_placeholder() {
        let dir = tempfile::tempdir().expect("create temp dir");
        write_hook(dir.path(), b"");

        assert!(front_door_hook_arg(dir.path()).is_err());
    }
}
