//! 主窗口四态解耦：隐藏、保存草稿后释放窗口、退出客户端、停止本地托管。
//!
//! [INPUT]
//! - runtime::ProductOrigin (POS: 产品页来源，重建主窗口直接落到同一来源)
//! - utils::window_reveal::reveal_window (POS: 已存在窗口带到前台)
//! - 前端事件 `app:save-drafts-and-release` 与命令 `acknowledge_window_release`
//! - 主窗口生命周期状态 MainWindowLifecycleState (POS: 释放中/已释放、草稿确认与待补发事件)
//!
//! [OUTPUT]
//! - show_main_window / show_main_window_with_event: 唤起或重建主窗口（托盘、单实例、快捷键共用）
//! - request_main_window_release: 保存草稿后销毁主窗口释放 WebView 内存，客户端与本地托管继续
//! - take_destroyed_release / is_main_window_released: 销毁事件区分释放窗口与退出客户端
//! - emit_to_main_or_queue: 主窗口不在时排队关键事件，重建页面加载后由前端取回
//!
//! [POS]
//! 窗口生命周期与本地托管彻底分开：释放主窗口不触发 graceful_shutdown、不停止 Python 后端；
//! 只有显式退出客户端（quit_gate/关窗退出）才走停机。主窗口重建直接加载 ProductOrigin 的产品页，
//! 不与壳页或开发来源漂移。

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;

use serde::Serialize;
use tauri::window::Color;
use tauri::{
    AppHandle, Emitter, Manager, Runtime, State, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
};

use crate::runtime::ProductOrigin;
use crate::utils::window_reveal::reveal_window;
use tauri::Url;

pub const MAIN_WINDOW_LABEL: &str = "main";
pub const SAVE_DRAFTS_EVENT: &str = "app:save-drafts-and-release";
const RELEASE_ACK_TIMEOUT: Duration = Duration::from_millis(500);

/// 主窗口销毁后排队、等待重建页面取回的事件。
#[derive(Debug, Clone, Serialize)]
pub struct PendingDesktopEvent {
    pub event: String,
    pub payload: serde_json::Value,
}

#[derive(Default)]
pub struct MainWindowLifecycleState {
    /// `destroy()` 已在途：下一次主窗口 Destroyed 是释放窗口而非退出客户端。
    release_in_progress: AtomicBool,
    /// 主窗口已释放到托盘：Tauri 因“最后一个窗口消失”询问退出时要拦住，保留托盘与本地托管。
    main_released: AtomicBool,
    draft_ack: Mutex<Option<tokio::sync::oneshot::Sender<()>>>,
    pending_events: Mutex<Vec<PendingDesktopEvent>>,
    /// Path + query + fragment of the page that was open when the window was released.
    last_route: Mutex<Option<String>>,
}

impl MainWindowLifecycleState {
    pub fn new() -> Self {
        Self::default()
    }

    fn acknowledge_release(&self) -> bool {
        let Some(sender) = self
            .draft_ack
            .lock()
            .ok()
            .and_then(|mut guard| guard.take())
        else {
            return false;
        };
        sender.send(()).is_ok()
    }

    fn remember_route(&self, route: Option<String>) {
        if let Ok(mut guard) = self.last_route.lock() {
            *guard = route;
        }
    }

    fn take_route(&self) -> Option<String> {
        self.last_route
            .lock()
            .ok()
            .and_then(|mut guard| guard.take())
    }

    fn drain_pending(&self, events: &[String]) -> Vec<PendingDesktopEvent> {
        let Ok(mut guard) = self.pending_events.lock() else {
            return Vec::new();
        };
        let mut drained = Vec::new();
        guard.retain(|pending| {
            if events.is_empty() || events.iter().any(|name| name == &pending.event) {
                drained.push(pending.clone());
                false
            } else {
                true
            }
        });
        drained
    }
}

fn activate_window<R: Runtime>(app: &AppHandle<R>) {
    #[cfg(target_os = "macos")]
    {
        let _ = app.set_activation_policy(tauri::ActivationPolicy::Regular);
    }
    #[cfg(not(target_os = "macos"))]
    let _ = app;
}

/// Captures the product-relative route (`path[?query][#fragment]`) if the window is on the managed origin.
fn capture_route_url(current: &Url, origin: &ProductOrigin) -> Option<String> {
    if current.origin().ascii_serialization() != origin.exact_origin() {
        return None;
    }
    let mut route = current.path().to_owned();
    if route.is_empty() {
        route.push('/');
    }
    if let Some(query) = current.query() {
        route.push('?');
        route.push_str(query);
    }
    if let Some(fragment) = current.fragment() {
        route.push('#');
        route.push_str(fragment);
    }
    Some(route)
}

/// Rebuilds a same-origin product URL from a captured route, rejecting protocol-relative or foreign paths.
fn restored_route_url(origin: &ProductOrigin, route: &str) -> Option<Url> {
    if !route.starts_with('/') || route.starts_with("//") {
        return None;
    }
    let base = origin.page_url(&[], &[]);
    let url = base.join(route).ok()?;
    if url.origin().ascii_serialization() != origin.exact_origin() {
        return None;
    }
    Some(url)
}

fn remember_window_route<R: Runtime>(app: &AppHandle<R>, window: &WebviewWindow<R>) {
    let Some(origin) = app.try_state::<ProductOrigin>() else {
        return;
    };
    let Some(state) = app.try_state::<MainWindowLifecycleState>() else {
        return;
    };
    let route = window
        .url()
        .ok()
        .and_then(|current| capture_route_url(&current, &origin));
    state.remember_route(route);
}

/// 按 tauri.conf.json 主窗口配置重建主窗口；直接加载产品来源，不经过壳页。
fn build_main_window<R: Runtime>(
    app: &AppHandle<R>,
    url: WebviewUrl,
) -> Result<WebviewWindow<R>, String> {
    let builder = WebviewWindowBuilder::new(app, MAIN_WINDOW_LABEL, url)
        .title("MyrmAgent")
        .inner_size(1280.0, 800.0)
        .min_inner_size(800.0, 600.0)
        .resizable(true)
        .fullscreen(false)
        .background_color(Color(10, 10, 10, 255))
        .visible(true)
        .focused(true);
    #[cfg(target_os = "macos")]
    let builder = builder
        .title_bar_style(tauri::TitleBarStyle::Overlay)
        .hidden_title(true);
    builder.build().map_err(|error| error.to_string())
}

/// 唤起主窗口；窗口已被释放时按当前 ProductOrigin 重建，并清掉“已释放”标记。
pub fn ensure_main_window<R: Runtime>(app: &AppHandle<R>) -> Result<WebviewWindow<R>, String> {
    if let Some(window) = app.get_webview_window(MAIN_WINDOW_LABEL) {
        reveal_window(&window)?;
        return Ok(window);
    }
    let origin = app
        .try_state::<ProductOrigin>()
        .ok_or_else(|| "Product origin is not available".to_string())?;
    let stored_route = app
        .try_state::<MainWindowLifecycleState>()
        .and_then(|state| state.take_route());
    let url = stored_route
        .as_deref()
        .and_then(|route| restored_route_url(&origin, route))
        .unwrap_or_else(|| origin.page_url(&[], &[]));
    let window = build_main_window(app, WebviewUrl::External(url))?;
    if let Some(state) = app.try_state::<MainWindowLifecycleState>() {
        state.main_released.store(false, Ordering::SeqCst);
    }
    Ok(window)
}

/// 托盘/单实例/快捷键的普通唤起：已有窗口就显示聚焦，没有就重建。
pub fn show_main_window<R: Runtime>(app: &AppHandle<R>) -> bool {
    activate_window(app);
    match ensure_main_window(app) {
        Ok(_) => true,
        Err(error) => {
            eprintln!("⚠️ Failed to show main window: {error}");
            false
        }
    }
}

/// 托盘带路由的唤起：旧窗口仍在时发原事件让前端路由；已释放重建时直接落到目标路由。
pub fn show_main_window_with_event<R: Runtime>(
    app: &AppHandle<R>,
    event_name: &str,
    route_segments: &[&str],
) -> bool {
    activate_window(app);
    if let Some(window) = app.get_webview_window(MAIN_WINDOW_LABEL) {
        if let Err(error) = reveal_window(&window) {
            eprintln!("⚠️ Failed to reveal main window: {error}");
        }
        let _ = window.emit(event_name, ());
        return true;
    }
    let url = match app.try_state::<ProductOrigin>() {
        Some(origin) => {
            if let Some(state) = app.try_state::<MainWindowLifecycleState>() {
                state.take_route();
            }
            WebviewUrl::External(origin.page_url(route_segments, &[]))
        }
        None => return show_main_window(app),
    };
    match build_main_window(app, url) {
        Ok(_) => {
            if let Some(state) = app.try_state::<MainWindowLifecycleState>() {
                state.main_released.store(false, Ordering::SeqCst);
            }
            true
        }
        Err(error) => {
            eprintln!("⚠️ Failed to recreate main window: {error}");
            false
        }
    }
}

/// 关闭到托盘：通知页面保存草稿（前端确认后立即销毁），超时仍执行销毁保证关窗可完成。
pub fn request_main_window_release<R: Runtime>(app: &AppHandle<R>) {
    let Some(window) = app.get_webview_window(MAIN_WINDOW_LABEL) else {
        return;
    };
    let Some(state) = app.try_state::<MainWindowLifecycleState>() else {
        let _ = app.run_on_main_thread(move || {
            let _ = window.destroy();
        });
        return;
    };
    remember_window_route(app, &window);
    if state.release_in_progress.swap(true, Ordering::SeqCst) {
        return;
    }
    let (ack_tx, ack_rx) = tokio::sync::oneshot::channel();
    if let Ok(mut guard) = state.draft_ack.lock() {
        *guard = Some(ack_tx);
    }
    if let Err(error) = window.emit(SAVE_DRAFTS_EVENT, ()) {
        eprintln!("⚠️ Failed to ask page to save drafts before release: {error}");
    }

    let app_handle = app.clone();
    let window_for_destroy = window.clone();
    tauri::async_runtime::spawn(async move {
        let _ = tokio::time::timeout(RELEASE_ACK_TIMEOUT, ack_rx).await;
        if let Some(state) = app_handle.try_state::<MainWindowLifecycleState>() {
            if let Ok(mut guard) = state.draft_ack.lock() {
                guard.take();
            }
        }
        let app_on_failure = app_handle.clone();
        let dispatched = app_handle.run_on_main_thread(move || {
            if let Err(error) = window_for_destroy.destroy() {
                eprintln!("⚠️ Failed to release main window: {error}");
                if let Some(state) = app_on_failure.try_state::<MainWindowLifecycleState>() {
                    state.release_in_progress.store(false, Ordering::SeqCst);
                }
            }
        });
        if let Err(error) = dispatched {
            eprintln!("⚠️ Failed to schedule main window release: {error}");
            if let Some(state) = app_handle.try_state::<MainWindowLifecycleState>() {
                state.release_in_progress.store(false, Ordering::SeqCst);
            }
        }
    });
}

/// Destroyed 事件里消费本次销毁的意图：只有“释放窗口”返回 true 并标记主窗口已释放。
pub fn take_destroyed_release<R: Runtime>(app: &AppHandle<R>, label: &str) -> bool {
    if label != MAIN_WINDOW_LABEL {
        return false;
    }
    let Some(state) = app.try_state::<MainWindowLifecycleState>() else {
        return false;
    };
    let released = state.release_in_progress.swap(false, Ordering::SeqCst);
    if released {
        state.main_released.store(true, Ordering::SeqCst);
    }
    released
}

/// 释放主窗口期间（销毁在途）或已释放到托盘时，客户端都应继续运行；Tauri 的退出请求要拦住。
pub fn keeps_client_alive_for_window_release<R: Runtime>(app: &AppHandle<R>) -> bool {
    app.try_state::<MainWindowLifecycleState>()
        .is_some_and(|state| {
            state.release_in_progress.load(Ordering::SeqCst)
                || state.main_released.load(Ordering::SeqCst)
        })
}

/// 把需要主窗口接收的关键事件直接发给在线窗口；主窗口已释放时排队重建并待页面取回。
pub fn emit_to_main_or_queue<R: Runtime, P: Serialize + Clone>(
    app: &AppHandle<R>,
    event: &str,
    payload: P,
) {
    if app.get_webview_window(MAIN_WINDOW_LABEL).is_some() {
        if let Err(error) = app.emit(event, payload) {
            eprintln!("⚠️ Failed to emit {event} to main window: {error}");
        }
        return;
    }
    let queued = serde_json::to_value(&payload).unwrap_or(serde_json::Value::Null);
    if let Some(state) = app.try_state::<MainWindowLifecycleState>() {
        if let Ok(mut guard) = state.pending_events.lock() {
            guard.push(PendingDesktopEvent {
                event: event.to_string(),
                payload: queued,
            });
        }
    }
    show_main_window(app);
}

/// 前端保存完草稿后确认释放；Rust 收到后立即销毁主窗口。
#[tauri::command]
pub fn acknowledge_window_release(state: State<'_, MainWindowLifecycleState>) -> bool {
    state.acknowledge_release()
}

/// 重建页面取走等待补发的关键事件（只取所请求的事件名，其余留给别的监听者）。
#[tauri::command]
pub fn take_pending_window_events(
    events: Vec<String>,
    state: State<'_, MainWindowLifecycleState>,
) -> Vec<PendingDesktopEvent> {
    state.drain_pending(&events)
}

#[cfg(test)]
mod tests {
    use super::{
        capture_route_url, emit_to_main_or_queue, ensure_main_window,
        keeps_client_alive_for_window_release, restored_route_url, show_main_window_with_event,
        take_destroyed_release, MainWindowLifecycleState, PendingDesktopEvent,
    };
    use crate::runtime::ProductOrigin;
    use tauri::test::{mock_builder, mock_context, noop_assets, MockRuntime};
    use tauri::Manager;

    fn mock_app() -> tauri::App<MockRuntime> {
        let app = mock_builder()
            .build(mock_context(noop_assets()))
            .expect("mock app builds");
        app.manage(ProductOrigin::new(3777));
        app.manage(MainWindowLifecycleState::new());
        app
    }

    #[test]
    fn recreating_the_main_window_uses_the_managed_product_origin() {
        let app = mock_app();
        let window = ensure_main_window(app.handle()).expect("main window created");

        assert_eq!(window.label(), "main");
        assert_eq!(
            window.url().expect("url").as_str(),
            "http://127.0.0.1:3777/"
        );
        ensure_main_window(app.handle()).expect("existing main window is reused");
        assert_eq!(app.webview_windows().len(), 1);
    }

    #[test]
    fn tray_route_recreates_the_released_main_window_directly_on_its_route() {
        let app = mock_app();
        assert!(show_main_window_with_event(
            app.handle(),
            "tray:settings",
            &["settings"]
        ));
        let window = app
            .get_webview_window("main")
            .expect("main window rebuilt for tray route");
        assert_eq!(
            window.url().expect("url").as_str(),
            "http://127.0.0.1:3777/settings"
        );
    }

    #[test]
    fn events_raised_while_the_main_window_is_released_are_queued() {
        let app = mock_app();
        emit_to_main_or_queue(
            app.handle(),
            "appshot-captured",
            serde_json::json!({ "windowTitle": "Editor" }),
        );
        assert!(app.get_webview_window("main").is_some());
        let pending = app
            .state::<MainWindowLifecycleState>()
            .drain_pending(&["appshot-captured".to_string()]);
        assert_eq!(pending.len(), 1);
        assert_eq!(pending[0].event, "appshot-captured");
        assert_eq!(pending[0].payload["windowTitle"], "Editor");
    }

    #[test]
    fn window_release_survives_once_and_clears_after_recreation() {
        let app = mock_app();
        let state = app.state::<MainWindowLifecycleState>();
        state
            .release_in_progress
            .store(true, std::sync::atomic::Ordering::SeqCst);

        assert!(take_destroyed_release(app.handle(), "main"));
        assert!(keeps_client_alive_for_window_release(app.handle()));
        assert!(!take_destroyed_release(app.handle(), "main"));

        ensure_main_window(app.handle()).expect("recreated main window");
        assert!(!keeps_client_alive_for_window_release(app.handle()));
    }

    #[test]
    fn route_capture_and_restore_round_trips_only_product_routes() {
        let origin = ProductOrigin::new(3777);
        let current: tauri::Url = "http://127.0.0.1:3777/settings/account?tab=security#top"
            .parse()
            .expect("url");
        let route = capture_route_url(&current, &origin).expect("same origin route captured");
        assert_eq!(route, "/settings/account?tab=security#top");
        assert_eq!(
            restored_route_url(&origin, &route)
                .expect("route restored")
                .as_str(),
            current.as_str()
        );
        assert_eq!(
            capture_route_url(
                &"https://evil.example/settings".parse().expect("url"),
                &origin
            ),
            None
        );
        assert_eq!(restored_route_url(&origin, "//evil.example/x"), None);
        assert_eq!(restored_route_url(&origin, "relative"), None);
    }

    #[test]
    fn released_route_is_restored_when_the_main_window_is_recreated() {
        let app = mock_app();
        app.state::<MainWindowLifecycleState>()
            .remember_route(Some("/settings/account?tab=security".to_string()));

        let window = ensure_main_window(app.handle()).expect("main window recreated");
        assert_eq!(
            window.url().expect("url").as_str(),
            "http://127.0.0.1:3777/settings/account?tab=security"
        );
        assert!(app
            .state::<MainWindowLifecycleState>()
            .take_route()
            .is_none());
    }

    #[test]
    fn tray_route_clears_a_stale_released_route() {
        let app = mock_app();
        app.state::<MainWindowLifecycleState>()
            .remember_route(Some("/settings/account".to_string()));
        assert!(show_main_window_with_event(
            app.handle(),
            "tray:apps",
            &["artifacts"]
        ));
        let window = app.get_webview_window("main").expect("window");
        assert_eq!(
            window.url().expect("url").as_str(),
            "http://127.0.0.1:3777/artifacts"
        );
        assert!(app
            .state::<MainWindowLifecycleState>()
            .take_route()
            .is_none());
    }

    #[test]
    fn draft_ack_resolves_the_pending_release_once() {
        let state = MainWindowLifecycleState::new();
        let (tx, rx) = tokio::sync::oneshot::channel();
        *state.draft_ack.lock().expect("ack lock") = Some(tx);

        assert!(state.acknowledge_release());
        assert!(rx.blocking_recv().is_ok());
        assert!(!state.acknowledge_release());
    }

    #[test]
    fn pending_events_are_drained_by_requested_names_only() {
        let state = MainWindowLifecycleState::new();
        state.pending_events.lock().expect("pending lock").extend([
            PendingDesktopEvent {
                event: "appshot-captured".into(),
                payload: serde_json::json!({ "n": 1 }),
            },
            PendingDesktopEvent {
                event: "theme-package-open".to_string(),
                payload: serde_json::json!({"n": 2}),
            },
            PendingDesktopEvent {
                event: "appshot-captured".into(),
                payload: serde_json::json!({ "n": 3 }),
            },
        ]);

        let shot = state.drain_pending(&["appshot-captured".to_string()]);
        assert_eq!(shot.len(), 2);
        assert!(shot.iter().all(|item| item.event == "appshot-captured"));
        let rest = state.drain_pending(&[]);
        assert_eq!(rest.len(), 1);
        assert_eq!(rest[0].event, "theme-package-open");
    }
}
