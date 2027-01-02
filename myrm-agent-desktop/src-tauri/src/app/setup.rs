//! Tauri `setup` 钩子：配置管理、快捷键注册、Sidecar 与静态 SPA 自启动；
//! 以及应用级窗口事件（关闭到托盘释放窗口、主窗口销毁保留客户端或退出客户端，策略见 `window_policy` / `main_window`）。

use std::sync::Mutex;

use tauri::{Emitter, Manager};
use tauri_plugin_global_shortcut::GlobalShortcutExt;

use super::main_window;
use super::window_policy::{self, AppWindows, CloseAction, DestroyedAction};
use super::{lifecycle, menu, quit_gate, tray};
use crate::commands::app_surface::{app_has_tray, on_app_window_destroyed, AppSurfaceRegistry};
use crate::config::{BackendConfig, ConfigManager, FrontendConfig};
use crate::runtime::{
    start_backend_with_config, start_static_frontend, ProductOrigin, PythonBackend,
    SetupTokenState, StaticFrontend, APPSHOT_SHORTCUT_STR, INLINE_INPUT_SHORTCUT_STR,
    VOICE_PTT_SHORTCUT_STR,
};
use crate::{commands, ipc_security, runtime, utils};

pub fn on_setup(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    // 先回收上一次运行遗留的孤儿子进程（Python Sidecar），否则端口被占导致启动失败。
    crate::runtime::child_reaper::reap_orphaned_children(app.handle());
    println!("🚀 Initializing MyrmAgent...");

    match utils::updater_safety::check_updater_pubkey_safety() {
        utils::updater_safety::UpdaterPubkeySafety::Safe => {
            println!("🔐 Updater pubkey verified, OTA channel is secure");
        }
        utils::updater_safety::UpdaterPubkeySafety::PlaceholderDev => {}
        utils::updater_safety::UpdaterPubkeySafety::PlaceholderProd => {
            eprintln!("🚫 Production OTA disabled due to placeholder pubkey");
        }
        utils::updater_safety::UpdaterPubkeySafety::Invalid(reason) => {
            eprintln!("🚫 Updater config invalid: {reason}");
        }
    }

    let app_handle = app.handle().clone();
    std::thread::spawn(move || {
        if utils::quarantine::scan_and_silent_heal() {
            println!("⚠️ 检测到 com.apple.quarantine 属性且静默移除失败，需要提权修复");
            let _ = app_handle.emit("quarantine-detected", ());
        } else {
            println!("✅ 隔离属性检测通过或已静默修复");
        }
    });

    let config_manager =
        ConfigManager::new(app.handle()).expect("Failed to initialize config manager");

    let system_config = config_manager.load();
    println!("📋 Loaded config: {:?}", system_config);

    // 产品页（发布版为静态 SPA 回环页，Remote 来源）的 IPC 授权与须落到产品路由的窗口共用同一来源，
    // 且须在任一产品页发起 IPC 之前就绪。
    let frontend_config = FrontendConfig::from_system_config(&system_config);
    let product_origin =
        ProductOrigin::resolve(app.config().build.dev_url.as_ref(), frontend_config.port);
    ipc_security::register_product_capabilities(app, &product_origin)?;
    app.manage(product_origin);

    register_shortcut_from_config(app, &system_config.global_shortcut, "Global", None)?;
    register_shortcut_from_config(
        app,
        &system_config.appshot_shortcut,
        "Appshot",
        Some(&APPSHOT_SHORTCUT_STR),
    )?;
    register_shortcut_from_config(
        app,
        &system_config.voice_ptt_shortcut,
        "Voice PTT",
        Some(&VOICE_PTT_SHORTCUT_STR),
    )?;
    register_shortcut_from_config(
        app,
        &system_config.inline_input_shortcut,
        "Inline input",
        Some(&INLINE_INPUT_SHORTCUT_STR),
    )?;

    if system_config.enable_webui_mode {
        if system_config.enable_remote_access {
            println!("🌐 Running in WebUI Remote mode");
        } else {
            println!("🔒 Running in WebUI Local mode");
        }
    } else {
        println!("🖥️  Running in Desktop mode");
    }

    let is_auto_launched = std::env::args().any(|a| a == "--auto-launched");
    if is_auto_launched {
        println!("🔄 Auto-launched at login, running in background (tray only)");
    }

    if system_config.auto_launch_at_login {
        super::autostart::sync_login_item(app.handle(), true);
    }

    app.manage(config_manager);

    app.manage(main_window::MainWindowLifecycleState::new());

    app.manage(SetupTokenState {
        token: Mutex::new(None),
    });

    let process_registry = runtime::ProcessRegistry::new();
    app.manage(process_registry);

    app.manage(PythonBackend::new());
    app.manage(StaticFrontend::new());

    let remote_deferred = runtime::is_remote_follow_deferred(app.handle());
    // Identity discovery performs a bounded loopback probe and must never block the Tauri setup thread;
    // the backend task resolves this shared state and the static server reads the verified port dynamically.
    app.manage(runtime::LocalServiceState::pending());

    // 工位防窥帷幕 watcher：锁屏触发自动拉起帷幕（独立于后端生命周期的隐私层）。
    commands::privacy_curtain_watcher::spawn_privacy_curtain_watcher(app.handle().clone());

    // SIGTERM/SIGINT（logout、shutdown、kill、Ctrl+C）默认会直接杀死壳进程，留下 Python Sidecar
    // 被 reparent 到 init 继续占端口与 CPU。安装信号处理器把这几条路径也接到同一套停机流程。
    spawn_termination_signal_handler(app.handle().clone());

    if let Err(e) = tray::setup_tray(&app.handle().clone()) {
        println!("⚠️ Failed to setup tray: {e}");
    }

    if let Err(e) = menu::setup_app_menu(&app.handle().clone()) {
        println!("⚠️ Failed to setup app menu: {e}");
    }

    let backend_config = BackendConfig::from_system_config(&system_config);

    if remote_deferred {
        println!("🌐 Remote follow active, deferring local Python backend autostart");
    }

    let app_handle = app.handle().clone();
    let system_config_clone = system_config.clone();
    // Backend cold start must never delay the WebView. Start it in parallel with the static
    // SPA server so the user sees the UI immediately while Python imports/bundles warm up.
    let backend_app = app_handle.clone();
    let backend_config_clone = backend_config.clone();
    let backend_system_config = system_config_clone.clone();
    // 0 = still starting, 1 = ready, 2 = failed. The frontend may navigate before the
    // backend is ready, but a fast failure (foreign process owns the port) must keep
    // the shell's error modal instead of showing a UI backed by someone else's service.
    let backend_start_state = std::sync::Arc::new(std::sync::atomic::AtomicU8::new(0));
    let backend_start_state_for_frontend = backend_start_state.clone();
    // The WebView is ours (static SPA on a dedicated loopback port); its API layer already
    // gates business requests on backend readiness, so the UI does not wait out the
    // Python cold start behind the static shell. The only wait is the short grace below
    // that lets a fast backend failure keep the shell's error modal. A backend that
    // fails to start sends the window back to the shell with the reason (failure arm below).
    tauri::async_runtime::spawn(async move {
        if runtime::is_remote_follow_deferred(&backend_app) {
            println!("🌐 Remote follow active, local backend stays deferred");
            backend_app
                .state::<runtime::LocalServiceState>()
                .resolve(runtime::local_service::LocalServiceProbe::None);
            return;
        }
        let data_dir =
            crate::utils::data_dir::effective_dir(backend_system_config.custom_data_dir.as_deref());
        let probe = match tauri::async_runtime::spawn_blocking(move || {
            runtime::local_service::discover_local_service(&data_dir)
        })
        .await
        {
            Ok(probe) => probe,
            Err(error) => runtime::local_service::LocalServiceProbe::UnverifiedConflict(format!(
                "local service probe failed: {error}"
            )),
        };
        backend_app
            .state::<runtime::LocalServiceState>()
            .resolve(probe.clone());
        match probe {
            runtime::local_service::LocalServiceProbe::Verified(service) => {
                println!(
                    "🌐 Using verified managed local service at http://{}:{} (pid {}); not spawning a desktop sidecar",
                    service.host, service.port, service.pid
                );
                backend_start_state.store(1, std::sync::atomic::Ordering::SeqCst);
                return;
            }
            runtime::local_service::LocalServiceProbe::UnverifiedConflict(reason) => {
                backend_start_state.store(2, std::sync::atomic::Ordering::SeqCst);
                let error = managed_service_conflict_message(&reason);
                eprintln!("❌ {error}");
                tray::update_native_tray_status(
                    &backend_app,
                    "error",
                    "MyrmAgent - Local service identity could not be verified",
                );
                let _ = backend_app.emit("backend-start-failed", error.clone());
                if let Some(window) = backend_app.get_webview_window("main") {
                    if let Ok(mut url) = "tauri://localhost".parse::<tauri::Url>() {
                        url.query_pairs_mut().append_pair("startup_error", &error);
                        let _ = window.navigate(url);
                    }
                }
                return;
            }
            runtime::local_service::LocalServiceProbe::None => {}
        }
        let backend_state = backend_app.state::<PythonBackend>();
        let backend_port = BackendConfig::from_system_config(&backend_system_config).port;
        match start_backend_with_config(backend_app.clone(), backend_state, backend_config_clone)
            .await
        {
            Ok(msg) => {
                println!("✅ {}", msg);
                backend_start_state.store(1, std::sync::atomic::Ordering::SeqCst);
                runtime::spawn_backend_monitors(&backend_app, backend_port);
            }
            Err(e) => {
                backend_start_state.store(2, std::sync::atomic::Ordering::SeqCst);
                eprintln!("❌ Failed to auto-start backend: {}", e);
                let tooltip =
                    "MyrmAgent - Backend failed to start. Restart the app or check Settings.";
                tray::update_native_tray_status(&backend_app, "error", tooltip);
                let _ = backend_app.emit("backend-start-failed", e.clone());
                // The shell listener may not be bound yet on a very early failure; put the
                // reason in the shell URL as well so the modal is guaranteed to show.
                if let Some(window) = backend_app.get_webview_window("main") {
                    if let Ok(mut url) = "tauri://localhost".parse::<tauri::Url>() {
                        url.query_pairs_mut().append_pair("startup_error", &e);
                        let _ = window.navigate(url);
                    }
                }
            }
        }
    });

    tauri::async_runtime::spawn(async move {
        // Dev builds load the Vite dev server through devUrl (:3000); release builds start the in-process static
        // server on the fixed loopback port and navigate the WebView there once it answers.
        if cfg!(debug_assertions) {
            println!(
                "🛠️  Debug build: keeping devUrl as the WebView host, static server not started"
            );
            return;
        }
        println!("🌐 Starting in-process static frontend...");

        let frontend_state = app_handle.state::<StaticFrontend>();
        let frontend_port = frontend_config.port;
        match start_static_frontend(app_handle.clone(), frontend_state, frontend_config).await {
            Ok(msg) => {
                println!("✅ {}", msg);
                // A fast failure (foreign process owns the port) must keep the shell's error modal; a normal
                // cold start is still "starting" after 2s and navigates without waiting for the backend.
                let deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
                let service_probe_deadline = deadline + std::time::Duration::from_secs(2);
                loop {
                    match backend_start_state_for_frontend.load(std::sync::atomic::Ordering::SeqCst)
                    {
                        2 => {
                            eprintln!("❌ Skip WebUI navigation: backend failed to start.");
                            return;
                        }
                        1 => break,
                        _ if std::time::Instant::now() >= deadline => {
                            let service_resolved = app_handle
                                .try_state::<runtime::LocalServiceState>()
                                .is_none_or(|state| state.is_resolved());
                            if service_resolved
                                || std::time::Instant::now() >= service_probe_deadline
                            {
                                break;
                            }
                            tokio::time::sleep(std::time::Duration::from_millis(100)).await;
                        }
                        _ => tokio::time::sleep(std::time::Duration::from_millis(100)).await,
                    }
                }
                if let Some(window) = app_handle.get_webview_window("main") {
                    if let Err(e) = window.navigate(ProductOrigin::standalone_root(frontend_port)) {
                        eprintln!("❌ Failed to navigate main window: {}", e);
                    }
                }
            }
            Err(e) => {
                eprintln!("❌ Failed to start static frontend: {}", e);
                let tooltip = "MyrmAgent - UI failed to start. Restart the app.".to_string();
                tray::update_native_tray_status(&app_handle, "error", &tooltip);
                let _ = app_handle.emit("frontend-start-failed", e.clone());
            }
        }
    });

    if let Some(window) = app.get_webview_window("main") {
        if is_auto_launched {
            #[cfg(target_os = "macos")]
            {
                let _ = app
                    .handle()
                    .set_activation_policy(tauri::ActivationPolicy::Accessory);
            }
        } else {
            let _ = window.show();
            let _ = window.set_focus();
        }
    }

    runtime::handle_startup_args(app.handle());

    Ok(())
}

fn managed_service_conflict_message(reason: &str) -> String {
    format!(
        "A local Myrm service identity exists but could not be verified: {reason}. Refusing to start a desktop backend to avoid a data directory conflict. Recover with: myrm service status, myrm service restart, or myrm service uninstall."
    )
}

/// 把 SIGTERM / SIGINT 接入统一停机流程（仅 Unix；Windows 关闭走窗口/托盘事件）。
#[cfg(unix)]
fn spawn_termination_signal_handler(app_handle: tauri::AppHandle) {
    tauri::async_runtime::spawn(async move {
        use tokio::signal::unix::{signal, SignalKind};

        let (Ok(mut term), Ok(mut int)) = (
            signal(SignalKind::terminate()),
            signal(SignalKind::interrupt()),
        ) else {
            eprintln!("⚠️ Could not install termination signal handlers");
            return;
        };
        tokio::select! {
            _ = term.recv() => println!("🛑 SIGTERM received"),
            _ = int.recv() => println!("🛑 SIGINT received"),
        }
        lifecycle::shutdown_and_exit(app_handle, 0).await;
    });
}

#[cfg(not(unix))]
fn spawn_termination_signal_handler(_app_handle: tauri::AppHandle) {}

fn register_shortcut_from_config(
    app: &mut tauri::App,
    shortcut_config: &str,
    label: &str,
    store: Option<&std::sync::Mutex<String>>,
) -> Result<(), Box<dyn std::error::Error>> {
    if shortcut_config.is_empty() {
        return Ok(());
    }
    use std::str::FromStr;
    match tauri_plugin_global_shortcut::Shortcut::from_str(shortcut_config) {
        Ok(shortcut) => {
            if let Some(mutex) = store {
                if let Ok(mut guard) = mutex.lock() {
                    *guard = format!("{shortcut}");
                }
            }
            if let Err(e) = app.global_shortcut().register(shortcut) {
                println!("⚠️ Failed to register {label} shortcut: {}", e);
            } else {
                println!("{label} shortcut registered: {shortcut_config}");
            }
        }
        Err(_) => {
            println!("⚠️ Invalid {label} shortcut format: {shortcut_config}");
        }
    }
    Ok(())
}

/// 主窗口藏进托盘、或一个用户窗口消失之后重新决定 macOS 的激活策略：没有任何窗口还在用才退成 Accessory。
/// `leaving` 是正在被关闭或藏起来的窗口，此刻它的可见性读数不可信，一律不算。
#[cfg(target_os = "macos")]
pub(crate) fn settle_dock_icon<R: tauri::Runtime>(app: &tauri::AppHandle<R>, leaving: &str) {
    let windows = app.webview_windows();
    let in_use = |label: &str, window: &tauri::WebviewWindow<R>| {
        label != leaving
            && (window.is_visible().unwrap_or(false) || window.is_minimized().unwrap_or(false))
    };
    let main_in_use = windows.get("main").is_some_and(|w| in_use("main", w));
    let user_windows_in_use = windows
        .iter()
        .filter(|(label, w)| window_policy::is_user_window(label) && in_use(label, w))
        .count();
    if window_policy::drops_dock_icon(main_in_use, user_windows_in_use) {
        let _ = app.set_activation_policy(tauri::ActivationPolicy::Accessory);
    }
}

pub fn on_window_event(window: &tauri::Window, event: &tauri::WindowEvent) {
    match event {
        tauri::WindowEvent::CloseRequested { api, .. } => {
            let app = window.app_handle();
            let close_to_tray = app.state::<ConfigManager>().load().close_to_tray;
            let registry = app.state::<AppSurfaceRegistry>();
            let app_windows = AppWindows {
                closing_app_has_tray: app_has_tray(&registry, window.label()),
                open: quit_gate::app_window_count(app),
            };

            match window_policy::on_close_requested(window.label(), close_to_tray, app_windows) {
                CloseAction::ReleaseToTray => {
                    api.prevent_close();
                    main_window::request_main_window_release(app);
                }
                CloseAction::HideApp => {
                    let _ = window.hide();
                    api.prevent_close();

                    #[cfg(target_os = "macos")]
                    settle_dock_icon(app, window.label());
                }
                CloseAction::ConfirmQuit => {
                    api.prevent_close();
                    quit_gate::request_quit(app.clone());
                }
                CloseAction::Proceed => {}
            }
        }
        tauri::WindowEvent::Destroyed => {
            let app_handle = window.app_handle().clone();
            let released = main_window::take_destroyed_release(&app_handle, window.label());
            match window_policy::on_window_destroyed(window.label(), released) {
                DestroyedAction::StopApp => {
                    tauri::async_runtime::spawn(async move {
                        lifecycle::graceful_shutdown(app_handle.clone()).await;
                        lifecycle::shutdown_and_exit(app_handle, 0).await;
                    });
                }
                DestroyedAction::KeepRunning => {
                    on_app_window_destroyed(&app_handle, window.label());

                    #[cfg(target_os = "macos")]
                    if window.label() == main_window::MAIN_WINDOW_LABEL
                        || window_policy::is_user_window(window.label())
                    {
                        settle_dock_icon(&app_handle, window.label());
                    }
                }
            }
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn managed_service_conflict_message_names_recovery_commands() {
        let message = super::managed_service_conflict_message("identity mismatch");
        assert!(message.contains("identity mismatch"));
        assert!(message.contains("myrm service status"));
        assert!(message.contains("myrm service restart"));
        assert!(message.contains("myrm service uninstall"));
    }
}
