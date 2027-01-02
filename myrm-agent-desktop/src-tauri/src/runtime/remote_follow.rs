//! Remote Profile 跟随标记：Remote 激活时本地 Python 后端 defer 依据。
//!
//! [INPUT]
//! - Tauri AppHandle app_data_dir (POS: 桌面端应用数据目录)
//! - config::{BackendConfig, ConfigManager} (POS: 切回本地时按系统配置确保后端就绪)
//! - runtime::{spawn_backend_monitors, start_backend_with_config, PythonBackend} (POS: 后端生命周期编排)
//!
//! [OUTPUT]
//! - get_remote_follow / switch_remote_follow IPC
//! - is_remote_follow_deferred: setup 期同步判定
//!
//! [POS]
//! 连接态持久化（localStorage roster 在前端，defer 标记在 Rust 侧文件）。
//! 仅存布尔意图，不存 URL/token，避免密钥落盘。
//! switch_remote_follow 是切换唯一入口：切 remote 只落 flag 并广播，绝不停止已启用的本地托管
//! （后台任务继续跑完；纯云端启动时 setup 按 flag 不拉起本地后端）；切回本地确保后端在跑
//! （已运行则为无操作并重挂监控）；编排成功才落 flag，随后广播 `app:connections-changed`。

use std::fs;
use std::path::PathBuf;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};

use crate::config::{BackendConfig, ConfigManager};
use crate::runtime::{spawn_backend_monitors, start_backend_with_config, PythonBackend};

const REMOTE_FOLLOW_FILE: &str = "remote_follow.json";

/// 广播给前端的连接态变更事件 payload（驱动全窗口统一 reload）。
#[derive(Serialize, Clone)]
pub struct ConnectionsChanged {
    pub remote: bool,
}

fn follow_path(app: &AppHandle) -> PathBuf {
    app.path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join(REMOTE_FOLLOW_FILE)
}

fn read_deferred(path: &PathBuf) -> bool {
    fs::read_to_string(path)
        .ok()
        .and_then(|content| serde_json::from_str::<serde_json::Value>(&content).ok())
        .and_then(|value| value.get("deferred").and_then(|v| v.as_bool()))
        .unwrap_or(false)
}

fn write_follow_deferred(app: &AppHandle, deferred: bool) -> Result<(), String> {
    let path = follow_path(app);
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("Failed to create app data dir: {e}"))?;
    }
    let payload = serde_json::json!({ "deferred": deferred });
    let content = serde_json::to_string_pretty(&payload)
        .map_err(|e| format!("Failed to serialize flag: {e}"))?;
    fs::write(&path, content).map_err(|e| format!("Failed to write remote follow flag: {e}"))?;
    Ok(())
}

/// setup 期同步判定：Remote 跟随时跳过本地 Python 后端自启。
pub fn is_remote_follow_deferred(app: &AppHandle) -> bool {
    read_deferred(&follow_path(app))
}

/// 查询当前是否处于 Remote 跟随态。
#[tauri::command]
pub fn get_remote_follow(app: AppHandle) -> Result<bool, String> {
    Ok(read_deferred(&follow_path(&app)))
}

/// 切向 remote 时本地托管的处理计划：只改连接指向，不停已启用的本地托管。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum RemoteSwitchPlan {
    /// 切 remote：已启用的本地托管继续运行，绝不因切连接被强停。
    KeepLocalHosting,
    /// 切回本地：确保本地后端在跑，未运行时拉起并挂监控。
    EnsureLocalHosting,
}

fn remote_switch_plan(deferred: bool) -> RemoteSwitchPlan {
    if deferred {
        RemoteSwitchPlan::KeepLocalHosting
    } else {
        RemoteSwitchPlan::EnsureLocalHosting
    }
}

/// 切换 Remote 跟随态（切换连接档案的唯一 Rust 入口）。
///
/// deferred=true（切向 remote）：只落跟随意图并广播，不碰本地后端进程——
/// 已启用的本地托管继续跑完后台任务；纯云端模式在下次启动时由 setup 按 flag 跳过本地后端。
/// deferred=false（切回本地）：按当前系统配置确保后端在跑（已运行则保持并重挂健康监控）。
/// 编排成功后才落 flag（失败路径零 flag 副作用），随后广播 `app:connections-changed` 驱动全窗口 reload。
#[tauri::command]
pub async fn switch_remote_follow(
    app: AppHandle,
    backend: State<'_, PythonBackend>,
    deferred: bool,
) -> Result<(), String> {
    match remote_switch_plan(deferred) {
        RemoteSwitchPlan::KeepLocalHosting => {
            write_follow_deferred(&app, true)?;
        }
        RemoteSwitchPlan::EnsureLocalHosting => {
            let config_manager = app.state::<ConfigManager>();
            let system_config = config_manager.load();
            let backend_config = BackendConfig::from_system_config(&system_config);
            let port = backend_config.port;
            let data_dir =
                crate::utils::data_dir::effective_dir(system_config.custom_data_dir.as_deref());
            let probe = match tauri::async_runtime::spawn_blocking(move || {
                crate::runtime::local_service::discover_local_service(&data_dir)
            })
            .await
            {
                Ok(probe) => probe,
                Err(error) => crate::runtime::local_service::LocalServiceProbe::UnverifiedConflict(
                    format!("local service probe failed: {error}"),
                ),
            };
            if let Some(state) = app.try_state::<crate::runtime::LocalServiceState>() {
                state.resolve(probe.clone());
            }
            match probe {
                crate::runtime::local_service::LocalServiceProbe::Verified(_) => {
                    // Managed service is already alive outside this desktop; do not spawn or monitor a sidecar.
                }
                crate::runtime::local_service::LocalServiceProbe::UnverifiedConflict(reason) => {
                    return Err(format!(
                        "A local Myrm service identity exists but could not be verified: {reason}; refusing to start a desktop backend"
                    ));
                }
                crate::runtime::local_service::LocalServiceProbe::None => {
                    start_backend_with_config(app.clone(), backend, backend_config)
                        .await
                        .map_err(|e| format!("Failed to start local backend: {e}"))?;
                    spawn_backend_monitors(&app, port);
                }
            }
            write_follow_deferred(&app, false)?;
        }
    }

    let _ = app.emit(
        "app:connections-changed",
        ConnectionsChanged { remote: deferred },
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    #[test]
    fn switching_to_remote_keeps_local_hosting_running() {
        assert_eq!(
            super::remote_switch_plan(true),
            super::RemoteSwitchPlan::KeepLocalHosting
        );
        assert_eq!(
            super::remote_switch_plan(false),
            super::RemoteSwitchPlan::EnsureLocalHosting
        );
    }

    #[test]
    fn missing_file_means_not_deferred() {
        let path = PathBuf::from("/nonexistent-remote-follow-flag.json");
        assert!(!super::read_deferred(&path));
    }

    #[test]
    fn malformed_file_means_not_deferred() {
        let dir = std::env::temp_dir();
        let path = dir.join("myrm-remote-follow-malformed.json");
        let _ = std::fs::write(&path, "not-json");
        assert!(!super::read_deferred(&path));
        let _ = std::fs::remove_file(&path);
    }
}
