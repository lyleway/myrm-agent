//! 系统配置相关的 Tauri 命令
//!
//! [INPUT]
//! - crate::config::{ConfigManager, SystemConfig} (POS: 桌面配置持久化管理)
//! - crate::commands::data_migration (POS: 数据目录迁移核心引擎)
//! - crate::runtime::{start_backend_with_config, stop_backend} (POS: Sidecar 生命周期编排)
//! - crate::ipc_security (POS: 敏感操作鉴权与确认弹窗)
//! - crate::app::autostart (POS: 系统登录项同步)
//! - crate::utils::data_dir (POS: 迁移前的数据根目录解析；目录被固定时拒绝迁移)
//!
//! [OUTPUT]
//! - `load_system_config`: 加载系统运行时配置
//! - `save_system_config`: 保存系统配置；先写 `desktop_runtime.json` 离席桥，配置落盘失败则回滚 runtime；成功后同步系统登录项
//! - `migrate_data_dir`: 迁移数据存储根目录并重启后端服务；目录由环境变量或开发构建固定时直接拒绝
//!
//! [POS]
//! 桌面端系统配置 IPC 命令接口。处理前端设置页面的读取、保存与数据存储路径迁移编排。

use std::path::Path;
use std::time::Duration;

use crate::config::{BackendConfig, ConfigManager, SystemConfig};
use crate::ipc_security::{self, SensitiveAction};
use crate::utils::data_dir;
use tauri::State;

/// 加载系统配置
#[tauri::command]
pub async fn load_system_config(
    config_manager: State<'_, ConfigManager>,
) -> Result<SystemConfig, String> {
    Ok(config_manager.load())
}

/// 保存系统配置
#[tauri::command]
pub async fn save_system_config(
    app: tauri::AppHandle,
    config: SystemConfig,
    config_manager: State<'_, ConfigManager>,
) -> Result<(), String> {
    let previous = config_manager.load();
    crate::commands::desktop_runtime_state::sync_locked_use_enabled(
        &app,
        config.locked_use_enabled,
    )
    .map_err(|e| format!("Failed to sync away-mode runtime bridge: {e}"))?;
    if let Err(save_err) = config_manager.save(&config) {
        let _ = crate::commands::desktop_runtime_state::sync_locked_use_enabled(
            &app,
            previous.locked_use_enabled,
        );
        return Err(save_err);
    }

    crate::app::autostart::sync_login_item(&app, config.auto_launch_at_login);

    Ok(())
}

/// 重置为默认配置（同步 OS 级别 autolaunch 状态）
#[tauri::command]
pub async fn reset_system_config(
    app: tauri::AppHandle,
    config_manager: State<'_, ConfigManager>,
) -> Result<SystemConfig, String> {
    let previous = config_manager.load();
    config_manager.reset()?;
    let config = config_manager.load();
    if let Err(sync_err) = crate::commands::desktop_runtime_state::sync_locked_use_enabled(
        &app,
        config.locked_use_enabled,
    ) {
        let _ = config_manager.save(&previous);
        let _ = crate::commands::desktop_runtime_state::sync_locked_use_enabled(
            &app,
            previous.locked_use_enabled,
        );
        return Err(format!(
            "Failed to sync away-mode runtime bridge: {sync_err}"
        ));
    }

    crate::app::autostart::sync_login_item(&app, config.auto_launch_at_login);

    Ok(config)
}

/// 获取当前运行模式
#[tauri::command]
pub async fn get_current_mode(config_manager: State<'_, ConfigManager>) -> Result<String, String> {
    let config = config_manager.load();
    Ok(if config.enable_webui_mode {
        "webui".to_string()
    } else {
        "desktop".to_string()
    })
}

/// Parses the liveness SSOT into the reason a restart must wait; `None` means idle/unavailable.
pub(crate) fn restart_busy_reason(liveness: &serde_json::Value) -> Option<String> {
    let state = liveness.get("state").and_then(serde_json::Value::as_str);
    let agents = liveness.get("agents");
    let active_agents = agents
        .and_then(|value| value.get("activeCount"))
        .and_then(serde_json::Value::as_u64)
        .unwrap_or(0);
    let background_runs = agents
        .and_then(|value| value.get("backgroundRunCount"))
        .and_then(serde_json::Value::as_u64)
        .unwrap_or(0);
    let background_shell_jobs = liveness
        .get("backgroundShellJobCount")
        .and_then(serde_json::Value::as_u64)
        .unwrap_or(0);
    if state == Some("draining") {
        return Some("backend is draining active tasks".to_string());
    }
    if state == Some("busy") || active_agents > 0 || background_runs > 0 {
        return Some(format!(
            "{} active agent task(s) and {} background run(s) are still running",
            active_agents, background_runs
        ));
    }
    if background_shell_jobs > 0 {
        return Some(format!(
            "{} background shell job(s) are still running",
            background_shell_jobs
        ));
    }
    None
}

fn liveness_http_block_reason(status: u16) -> Option<String> {
    if matches!(status, 429 | 503) {
        Some(format!(
            "backend liveness probe returned HTTP {status}; tasks may still be running"
        ))
    } else {
        None
    }
}

async fn active_task_block_reason(app: &tauri::AppHandle) -> Option<String> {
    use tauri::Manager;

    let managed_service_port = crate::runtime::local_service::current_local_service_port(app);
    let local_backend_running = app
        .try_state::<crate::runtime::PythonBackend>()
        .is_some_and(|backend| {
            backend
                .process
                .lock()
                .map(|mut guard| match guard.as_mut() {
                    None => false,
                    Some(child) => !matches!(child.try_wait(), Ok(Some(_))),
                })
                .unwrap_or(false)
        });
    if managed_service_port.is_none() && !local_backend_running {
        return None;
    }
    let config = app.try_state::<ConfigManager>()?.load();
    let port =
        managed_service_port.unwrap_or_else(|| BackendConfig::from_system_config(&config).port);
    let client = reqwest::Client::builder()
        .timeout(Duration::from_millis(2500))
        .build()
        .ok()?;
    let url = format!("http://127.0.0.1:{port}/api/v1/health/liveness");
    let response = match client.get(url).send().await {
        Ok(response) => response,
        Err(error) if error.is_timeout() => {
            return Some(
                "backend liveness probe timed out; tasks may still be running".to_string(),
            );
        }
        // Port not listening (crashed backend) must stay restartable through recovery entry points.
        Err(error) if error.is_connect() => return None,
        Err(_) => return None,
    };
    if let Some(reason) = liveness_http_block_reason(response.status().as_u16()) {
        return Some(reason);
    }
    if !response.status().is_success() {
        return None;
    }
    let liveness: serde_json::Value = response.json().await.ok()?;
    restart_busy_reason(&liveness)
}

/// 重启应用（先触发受控优雅停机与进程树排空，确保零文件锁与端口释放；有活跃任务时拒绝重启）
#[tauri::command]
pub async fn restart_app(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(reason) = active_task_block_reason(&app).await {
        return Err(format!(
            "RESTART_BUSY: Cannot restart while {reason}. Stop the tasks or wait for them to finish first."
        ));
    }
    println!("🔄 Gracefully stopping sidecars before restart...");
    crate::app::lifecycle::graceful_shutdown(app.clone()).await;
    println!("🔄 Relaunching application...");
    app.restart();
}

#[cfg(test)]
mod restart_guard_tests {
    use super::{liveness_http_block_reason, restart_busy_reason};
    use serde_json::json;

    #[test]
    fn busy_liveness_blocks_restart() {
        let busy = json!({
            "state": "busy",
            "agents": { "activeCount": 1, "backgroundRunCount": 0 },
            "backgroundShellJobCount": 0
        });
        assert!(restart_busy_reason(&busy).is_some());

        let draining = json!({
            "state": "draining",
            "agents": { "activeCount": 0, "backgroundRunCount": 0 }
        });
        assert!(restart_busy_reason(&draining).is_some());

        let background_run = json!({
            "state": "idle",
            "agents": { "activeCount": 0, "backgroundRunCount": 1 }
        });
        assert!(restart_busy_reason(&background_run).is_some());

        let shell_job = json!({
            "state": "idle",
            "agents": { "activeCount": 0, "backgroundRunCount": 0 },
            "backgroundShellJobCount": 2
        });
        assert!(restart_busy_reason(&shell_job).is_some());
    }

    #[test]
    fn idle_or_unknown_liveness_allows_restart() {
        assert!(restart_busy_reason(&json!({
            "state": "idle",
            "agents": { "activeCount": 0, "backgroundRunCount": 0 },
            "backgroundShellJobCount": 0
        }))
        .is_none());
        assert!(restart_busy_reason(&json!({})).is_none());
    }

    #[test]
    fn overloaded_liveness_status_blocks_restart_but_other_failures_allow_recovery() {
        assert!(liveness_http_block_reason(503).is_some());
        assert!(liveness_http_block_reason(429).is_some());
        assert!(liveness_http_block_reason(500).is_none());
        assert!(liveness_http_block_reason(404).is_none());
    }
}

/// 绕过隐私黑名单强制截屏（用户点击 "Continue Anyway" 时触发）
#[tauri::command]
pub async fn force_appshot_capture(app: tauri::AppHandle) -> Result<(), String> {
    use crate::runtime::force_capture;
    force_capture(&app);
    Ok(())
}

/// 迁移数据目录到新路径：前置路径与容量预检、意图确认、动态全量数据同步与自愈容灾
#[tauri::command]
pub async fn migrate_data_dir(
    app: tauri::AppHandle,
    new_dir: String,
    action_ticket: String,
    config_manager: State<'_, ConfigManager>,
    backend: State<'_, crate::runtime::PythonBackend>,
) -> Result<String, String> {
    data_dir::ensure_relocatable()?;
    if crate::runtime::local_service::current_local_service(&app).is_some() {
        return Err(
            "A managed Myrm local service is running for this data directory; stop it first with: myrm service stop"
                .to_string(),
        );
    }
    if let Some(reason) = crate::runtime::local_service::current_local_service_conflict(&app) {
        return Err(format!(
            "A local Myrm service identity exists but could not be verified ({reason}); stop the service or resolve the conflict before migrating data"
        ));
    }

    // 0. 全局互斥锁，防止并发重复触发导致数据污染与竞态
    let _migration_guard = super::data_migration::acquire_migration_lock()?;

    let config = config_manager.load();
    let old_custom_data_dir = config.custom_data_dir.clone();
    let old_dir = data_dir::effective_dir(old_custom_data_dir.as_deref());
    let old_path = old_dir.as_path();
    let new_path = Path::new(&new_dir);

    // 1. 目标路径合法性、防嵌套递归与同名冲突预检
    super::data_migration::validate_target_directory(old_path, new_path)?;

    // 2. 磁盘可用容量硬预检（安全阈值：1.2x 源数据量 + 500MB）
    let required_size = super::data_migration::calculate_dir_size(old_path);
    let safety_margin = (required_size as f64 * 1.2) as u64 + 500 * 1024 * 1024;
    if let Some(available_space) = super::data_migration::get_available_disk_space(new_path) {
        if available_space < safety_margin {
            return Err(format!(
                "Insufficient disk space on target partition: available {} MB, required {} MB (with safety margin)",
                available_space / (1024 * 1024),
                safety_margin / (1024 * 1024)
            ));
        }
    }

    // 3. 消费敏感操作票据并弹窗要求用户最终确认
    ipc_security::consume_sensitive_ticket(SensitiveAction::MigrateDataDir, &action_ticket)?;
    ipc_security::require_sensitive_action_confirmation(
        &app,
        SensitiveAction::MigrateDataDir,
        Some(&new_dir),
    )
    .await?;

    println!("📦 Migrating data: {:?} → {:?}", old_path, new_path);

    // 4. 优雅停止后端服务（stop_backend 内部确认进程真正退出后才返回）
    crate::runtime::stop_backend(app.clone(), backend.clone()).await?;

    // 5. 动态条目全量迁移（异常时自动清理半成品并重启恢复旧后端）
    // 复用预检已算出的源体积作进度分母，避免对大目录做第二次全树遍历
    let migration_res = super::data_migration::perform_data_migration_with_progress(
        old_path,
        new_path,
        required_size,
        &|progress| {
            use tauri::Emitter;
            let _ = app.emit(
                "data-migration-progress",
                serde_json::json!({
                    "done_entries": progress.done_entries,
                    "total_entries": progress.total_entries,
                    "current_entry": progress.current_entry,
                    "bytes_copied": progress.bytes_copied,
                    "bytes_total": progress.bytes_total,
                }),
            );
        },
    );
    // 回滚重启后同样挂回健康监控，避免迁移路径留下的后端处于无人看护状态
    let restart_old_backend = |app: &tauri::AppHandle, config: &crate::config::SystemConfig| {
        let old_backend_config = crate::config::BackendConfig::from_system_config(config);
        let port = old_backend_config.port;
        let app_handle = app.clone();
        let backend_state = backend.clone();
        async move {
            let result = crate::runtime::start_backend_with_config(
                app_handle.clone(),
                backend_state,
                old_backend_config,
            )
            .await;
            if result.is_ok() {
                crate::runtime::spawn_backend_monitors(&app_handle, port);
            }
            result
        }
    };
    let copied_entries = match migration_res {
        Ok(list) => list,
        Err(copy_err) => {
            println!(
                "⚠️ Data migration failed: {}. Restoring original backend...",
                copy_err
            );
            let restart_res = restart_old_backend(&app, &config).await;
            let restart_msg = match restart_res {
                Ok(_) => "Original backend successfully restored.".to_string(),
                Err(e) => format!("Failed to restore original backend: {}", e),
            };
            return Err(format!(
                "Data migration failed: {}. Rollback performed: {}",
                copy_err, restart_msg
            ));
        }
    };

    // 5b. 拷贝后体积对账：拦截静默损坏，不一致则清理并回滚旧后端
    // 仅清理本次复制的条目，绝不动目标盘原有文件
    if let Err(verify_err) = super::data_migration::verify_migrated_size(old_path, new_path) {
        println!("⚠️ {}", verify_err);
        super::data_migration::cleanup_migrated_entries(new_path, &copied_entries);
        let restart_res = restart_old_backend(&app, &config).await;
        let restart_msg = match restart_res {
            Ok(_) => "Original backend successfully restored.".to_string(),
            Err(e) => format!("Failed to restore original backend: {}", e),
        };
        return Err(format!(
            "{}. Rollback performed: {}",
            verify_err, restart_msg
        ));
    }

    // 6. 持久化新路径配置并拉起新后端服务
    let mut new_config = config;
    new_config.custom_data_dir = Some(new_dir.clone());
    config_manager.save(&new_config)?;

    println!("✅ Migration complete. Restarting backend with new data root...");

    let backend_config = crate::config::BackendConfig::from_system_config(&new_config);
    let backend_port = backend_config.port;
    match crate::runtime::start_backend_with_config(app.clone(), backend.clone(), backend_config)
        .await
    {
        Ok(msg) => {
            crate::runtime::spawn_backend_monitors(&app, backend_port);
            Ok(format!("Migration complete, backend restarted: {}", msg))
        }
        Err(e) => {
            // 新后端健康门禁未过：配置自动指回旧目录并重启旧后端，避免断服悬空
            println!("⚠️ New backend failed health check: {}. Reverting...", e);
            let mut rollback_config = new_config;
            rollback_config.custom_data_dir = old_custom_data_dir;
            let _ = config_manager.save(&rollback_config);
            let old_backend_config =
                crate::config::BackendConfig::from_system_config(&rollback_config);
            let revert_port = old_backend_config.port;
            let revert_res =
                crate::runtime::start_backend_with_config(app.clone(), backend, old_backend_config)
                    .await;
            if revert_res.is_ok() {
                crate::runtime::spawn_backend_monitors(&app, revert_port);
            }
            let revert_msg = match revert_res {
                Ok(_) => "Reverted to original data directory and backend restored.".to_string(),
                Err(re) => format!("CRITICAL: revert also failed: {}. Original data untouched at {:?}; restart the app after fixing the cause.", re, old_path),
            };
            Err(format!(
                "Migration files copied, but new backend failed to start: {}. {}",
                e, revert_msg
            ))
        }
    }
}
