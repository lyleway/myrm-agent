//! Python 后端优雅停机序列层
//!
//! [INPUT]
//! - config::ConfigManager (POS: 桌面端系统配置与后端绑定端口)
//! - runtime::PythonBackend (POS: Sidecar 子进程句柄)
//! - runtime::ProcessRegistry (POS: 桌面受管进程注册中心)
//! - runtime::stop_backend_monitors (POS: watchdog/wake 统一停挂)
//! - utils::process_tree::kill_process_tree (POS: 进程强杀原语)
//!
//! [OUTPUT]
//! - graceful_stop_backend: 全部停机路径共享的优雅停序列（连接切换/配置迁移/应用退出）。
//!
//! [POS]
//! Python 后端停机序列单一职责层。停 monitors → 请求服务端 drain
//! （活跃 turns 完成 + WAL Checkpoint + 资源释放）→ 等待自退（reap 子进程）
//! → 兜底强杀后端进程及此刻仍挂在它名下的后代（含它启动、尚未脱离的后台命令）。

use std::time::Duration;

use tauri::{AppHandle, Manager, State};

use crate::config::{BackendConfig, ConfigManager, SystemConfig};
use crate::runtime::local_service;
use crate::runtime::PythonBackend;
use crate::utils::process_tree::kill_process_tree;

/// How long the shell waits for the server to finish its own lifespan cleanup.
/// A large data directory can take ~6 s to close Qdrant/schedulers; waiting that
/// long makes Cmd+Q feel hung. SQLite runs in crash-safe WAL mode, so cutting the
/// cleanup short and force-killing is safe: the next start recovers the WAL.
const GRACEFUL_EXIT_BUDGET: Duration = Duration::from_secs(2);

/// Request the backend to drain and exit by itself via the server's
/// graceful shutdown endpoint (drains active turns, flushes WAL, closes
/// resources, then SIGTERMs itself).
async fn request_graceful_shutdown(port: u16) -> Result<(), String> {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(2))
        .build()
        .map_err(|e| format!("Failed to create HTTP client: {}", e))?;

    let url = format!("http://127.0.0.1:{}/api/v1/system/shutdown", port);
    match client.post(&url).send().await {
        Ok(response) if response.status().is_success() => Ok(()),
        Ok(response) => Err(format!(
            "Shutdown signal failed with status: {}",
            response.status()
        )),
        Err(e) => Err(format!("Shutdown request failed: {}", e)),
    }
}

/// Wait for the backend to exit by itself, reaping the child so the state
/// reflects reality. Returns true when the process exited within the budget.
async fn wait_for_graceful_exit(backend: &State<'_, PythonBackend>, budget: Duration) -> bool {
    let deadline = tokio::time::Instant::now() + budget;
    while tokio::time::Instant::now() < deadline {
        let exited = {
            let mut process_guard = backend.process.lock().unwrap();
            match process_guard.as_mut() {
                None => true,
                Some(child) => matches!(child.try_wait(), Ok(Some(_))),
            }
        };
        if exited {
            let mut process_guard = backend.process.lock().unwrap();
            *process_guard = None;
            return true;
        }
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    false
}

/// Only a live child spawned by this desktop is ours to shut down. A verified managed local service
/// runs outside the desktop process and must survive desktop quit/restart.
fn shutdown_port_for_owned_backend(
    config: &SystemConfig,
    owns_child: bool,
    managed_service_active: bool,
) -> Option<u16> {
    if !owns_child || managed_service_active {
        return None;
    }
    let port = BackendConfig::from_system_config(config).port;
    (port > 0).then_some(port)
}

fn owns_live_backend_child(backend: &State<'_, PythonBackend>) -> bool {
    let mut process_guard = backend.process.lock().unwrap();
    match process_guard.as_mut() {
        None => false,
        Some(child) => match child.try_wait() {
            Ok(Some(_)) => {
                *process_guard = None;
                false
            }
            _ => true,
        },
    }
}

/// Graceful backend stop sequence shared by every stop path (connection
/// switch, config migration, app exit): stop monitors → request server-side
/// drain (drain turns, WAL checkpoint, close resources) → wait for
/// self-exit → force-kill the backend process and the descendants still
/// attached to it as last resort (the background commands it started that are
/// still linked to it die with it).
///
/// Stopping the monitors first is what keeps the watchdog from resurrecting
/// a backend that was stopped intentionally. Never sends shutdown to a port not owned by a
/// live desktop child, and never uses raw `api_port` (desktop mode runs on 8080 while `api_port`
/// defaults to 25808, the managed service port).
pub async fn graceful_stop_backend<R: tauri::Runtime>(
    app: &AppHandle<R>,
    backend: &State<'_, PythonBackend>,
) -> Result<String, String> {
    println!("Stopping Python backend (graceful)...");

    crate::runtime::stop_backend_monitors(app);

    if !owns_live_backend_child(backend) {
        println!("No desktop-owned backend process is running; leaving any managed local service untouched");
        return Ok("Backend is not running".to_string());
    }
    let managed_service_active = local_service::current_local_service(app).is_some();

    // Best-effort drain request: the server may already be down or the
    // config state unavailable; the force path below still force-kills the
    // backend process.
    if let Some(config_manager) = app.try_state::<ConfigManager>() {
        let system_config = config_manager.load();
        if let Some(port) =
            shutdown_port_for_owned_backend(&system_config, true, managed_service_active)
        {
            let _ = request_graceful_shutdown(port).await;
            if wait_for_graceful_exit(backend, GRACEFUL_EXIT_BUDGET).await {
                println!("Backend exited gracefully after shutdown signal");
                if let Some(registry) = app.try_state::<crate::runtime::ProcessRegistry>() {
                    let reg = registry.inner().clone();
                    tauri::async_runtime::spawn(async move {
                        reg.mark_stopped("sidecar:backend", Some(0)).await;
                    });
                }
                return Ok("Backend stopped gracefully".to_string());
            }
            println!("Backend did not self-exit in time, forcing kill...");
        }
    }

    let mut process_guard = backend.process.lock().unwrap();

    if let Some(mut child) = process_guard.take() {
        if let Some(registry) = app.try_state::<crate::runtime::ProcessRegistry>() {
            let reg = registry.inner().clone();
            tauri::async_runtime::spawn(async move {
                reg.mark_stopped("sidecar:backend", Some(0)).await;
            });
        }
        let pid = child.id();
        // 已自行退出的进程直接视为停止成功，避免误报阻断调用方
        if let Ok(Some(status)) = child.try_wait() {
            println!(
                "Backend already exited (root PID: {}, status: {})",
                pid, status
            );
            return Ok("Backend stopped successfully".to_string());
        }
        kill_process_tree(pid);
        if let Err(e) = child.kill() {
            // kill 失败但进程可能已死：再确认一次，确认已死即成功
            if let Ok(Some(status)) = child.try_wait() {
                println!(
                    "Backend exited during stop (root PID: {}, status: {})",
                    pid, status
                );
                return Ok("Backend stopped successfully".to_string());
            }
            return Err(format!("Failed to stop backend: {}", e));
        }
        // 确认进程真正退出后再返回：避免调用方在文件句柄未释放时即开始拷贝
        const EXIT_WAIT_ITERS: u32 = 100;
        for _ in 0..EXIT_WAIT_ITERS {
            match child.try_wait() {
                Ok(Some(status)) => {
                    println!(
                        "Backend exited after force kill (root PID: {}, status: {})",
                        pid, status
                    );
                    return Ok("Backend stopped successfully".to_string());
                }
                Ok(None) => std::thread::sleep(std::time::Duration::from_millis(100)),
                Err(e) => {
                    return Err(format!("Failed to confirm backend exit: {}", e));
                }
            }
        }
        Err(format!(
            "Backend process (root PID: {}) did not exit within 10s after kill",
            pid
        ))
    } else {
        Ok("Backend is not running".to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::{graceful_stop_backend, shutdown_port_for_owned_backend};
    use crate::config::{ConfigManager, SystemConfig};
    use crate::runtime::PythonBackend;
    use tauri::Manager;

    #[test]
    fn stopping_without_an_owned_child_sends_no_http_shutdown_to_the_configured_api_port() {
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).expect("bind");
        listener.set_nonblocking(true).expect("nonblocking");
        let port = listener.local_addr().expect("addr").port();
        let app = tauri::test::mock_builder()
            .build(tauri::test::mock_context(tauri::test::noop_assets()))
            .expect("mock app");
        let config_path = std::env::temp_dir().join(format!(
            "myrm-backend-stop-test-{}-{port}.json",
            std::process::id()
        ));
        let manager = ConfigManager::for_test(config_path.clone());
        manager
            .save(&SystemConfig {
                api_port: port,
                ..SystemConfig::default()
            })
            .expect("save config");
        app.manage(manager);
        app.manage(PythonBackend::new());
        let backend = app.state::<PythonBackend>();

        let result = tauri::async_runtime::block_on(graceful_stop_backend(app.handle(), &backend));

        let _ = std::fs::remove_file(&config_path);
        assert_eq!(result.unwrap(), "Backend is not running");
        match listener.accept() {
            Err(error) => assert_eq!(error.kind(), std::io::ErrorKind::WouldBlock),
            Ok(_) => panic!("graceful_stop_backend contacted a port it did not own"),
        }
    }

    #[test]
    fn shutdown_target_uses_the_actual_desktop_port_not_the_service_api_port() {
        let config = SystemConfig::default();
        assert_eq!(config.api_port, 25808);
        assert_eq!(
            shutdown_port_for_owned_backend(&config, true, false),
            Some(8080)
        );
    }

    #[test]
    fn shutdown_target_follows_webui_mode_when_it_owns_the_child() {
        let config = SystemConfig {
            enable_webui_mode: true,
            api_port: 25809,
            ..SystemConfig::default()
        };
        assert_eq!(
            shutdown_port_for_owned_backend(&config, true, false),
            Some(25809)
        );
    }

    #[test]
    fn shutdown_is_skipped_without_an_owned_child_or_when_a_managed_service_is_active() {
        let config = SystemConfig::default();
        assert_eq!(shutdown_port_for_owned_backend(&config, false, false), None);
        assert_eq!(shutdown_port_for_owned_backend(&config, true, true), None);
    }
}
