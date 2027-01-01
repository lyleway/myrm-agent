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
//! - request_main_window_release: 产品页确认草稿落盘后销毁主窗口释放 WebView 内存；确认失败或超时只隐藏保窗，壳页直接销毁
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

/// 前端对主窗口释放握手的回应：草稿落盘成功才销毁窗口；失败则只藏入托盘保住内存草稿。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ReleaseDecision {
    Destroy,
    KeepHidden,
}

#[derive(Default)]
pub struct MainWindowLifecycleState {
    /// `destroy()` 已在途：下一次主窗口 Destroyed 是释放窗口而非退出客户端。
    release_in_progress: AtomicBool,
    /// 主窗口已释放到托盘：Tauri 因“最后一个窗口消失”询问退出时要拦住，保留托盘与本地托管。
    main_released: AtomicBool,
    draft_ack: Mutex<Option<tokio::sync::oneshot::Sender<ReleaseDecision>>>,
    pending_events: Mutex<Vec<PendingDesktopEvent>>,
    /// Path + query + fragment of the page that was open when the window was released.
    last_route: Mutex<Option<String>>,
}

impl MainWindowLifecycleState {
    pub fn new() -> Self {
        Self::default()
    }

    fn acknowledge_release(&self, drafts_saved: bool) -> bool {
        let Some(sender) = self
            .draft_ack
            .lock()
            .ok()
            .and_then(|mut guard| guard.take())
        else {
            return false;
        };
        let decision = if drafts_saved {
            ReleaseDecision::Destroy
        } else {
            ReleaseDecision::KeepHidden
        };
        sender.send(decision).is_ok()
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

    fn cancel_release(&self) {
        self.release_in_progress.store(false, Ordering::SeqCst);
        self.take_route();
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

/// Product-origin pages may hold unsaved drafts and must hand-shake; the startup shell page
/// never mounts the editor. A missing URL or ProductOrigin cannot prove the page is safe,
/// so it falls back to the handshake (fail-closed).
fn requires_draft_handshake(current: Option<&Url>, origin: Option<&ProductOrigin>) -> bool {
    match (current, origin) {
        (Some(current), Some(origin)) => {
            current.origin().ascii_serialization() == origin.exact_origin()
        }
        _ => true,
    }
}

/// No acknowledgement (timeout or dropped channel) must preserve the window instead of assuming saved.
fn release_decision_from_ack(decision: Option<ReleaseDecision>) -> ReleaseDecision {
    decision.unwrap_or(ReleaseDecision::KeepHidden)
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

fn product_route(current: Option<&Url>, origin: Option<&ProductOrigin>) -> Option<String> {
    match (current, origin) {
        (Some(current), Some(origin)) => capture_route_url(current, origin),
        _ => None,
    }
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

/// 关闭到托盘：壳页没有可编辑内容，直接销毁释放 WebView；产品页发保存事件，
/// 只有前端明确确认 drafts_saved=true 才销毁，失败、超时或事件不可达都只隐藏窗口保住内存草稿。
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
    let current_url = window.url().ok();
    let origin = app.try_state::<ProductOrigin>();
    let origin_ref = origin.as_deref();
    let requires_handshake = requires_draft_handshake(current_url.as_ref(), origin_ref);
    state.remember_route(product_route(current_url.as_ref(), origin_ref));
    if state.release_in_progress.swap(true, Ordering::SeqCst) {
        return;
    }
    if !requires_handshake {
        finish_main_window_release(app.clone(), window, ReleaseDecision::Destroy);
        return;
    }
    let (ack_tx, ack_rx) = tokio::sync::oneshot::channel();
    if let Ok(mut guard) = state.draft_ack.lock() {
        *guard = Some(ack_tx);
    }
    if let Err(error) = window.emit(SAVE_DRAFTS_EVENT, ()) {
        eprintln!(
            "⚠️ Failed to ask page to save drafts before release: {error}; hiding main window"
        );
        finish_main_window_release(app.clone(), window, ReleaseDecision::KeepHidden);
        return;
    }

    let app_handle = app.clone();
    let window_for_release = window;
    tauri::async_runtime::spawn(async move {
        let decision = match tokio::time::timeout(RELEASE_ACK_TIMEOUT, ack_rx).await {
            Ok(Ok(decision)) => decision,
            Ok(Err(_)) => {
                eprintln!(
                    "⚠️ Draft save acknowledgement channel closed before release; hiding main window"
                );
                release_decision_from_ack(None)
            }
            Err(_) => {
                eprintln!(
                    "⚠️ Draft save acknowledgement timed out before release; hiding main window"
                );
                release_decision_from_ack(None)
            }
        };
        finish_main_window_release(app_handle, window_for_release, decision);
    });
}

fn finish_main_window_release<R: Runtime>(
    app: AppHandle<R>,
    window: WebviewWindow<R>,
    decision: ReleaseDecision,
) {
    if let Some(state) = app.try_state::<MainWindowLifecycleState>() {
        if let Ok(mut guard) = state.draft_ack.lock() {
            guard.take();
        }
    }
    let app_on_main = app.clone();
    let dispatched = app.run_on_main_thread(move || match decision {
        ReleaseDecision::Destroy => {
            if let Err(error) = window.destroy() {
                eprintln!("⚠️ Failed to release main window: {error}");
                if let Some(state) = app_on_main.try_state::<MainWindowLifecycleState>() {
                    state.release_in_progress.store(false, Ordering::SeqCst);
                }
            }
        }
        ReleaseDecision::KeepHidden => {
            eprintln!(
                "⚠️ Draft persistence not confirmed before window release; hiding main window to preserve unsaved drafts"
            );
            if let Err(error) = window.hide() {
                eprintln!("⚠️ Failed to hide main window after draft save failure: {error}");
            }
            if let Some(state) = app_on_main.try_state::<MainWindowLifecycleState>() {
                state.cancel_release();
            }
            #[cfg(target_os = "macos")]
            crate::app::setup::settle_dock_icon(&app_on_main, MAIN_WINDOW_LABEL);
        }
    });
    if let Err(error) = dispatched {
        eprintln!("⚠️ Failed to schedule main window release: {error}");
        if let Some(state) = app.try_state::<MainWindowLifecycleState>() {
            if decision == ReleaseDecision::KeepHidden {
                state.cancel_release();
            } else {
                state.release_in_progress.store(false, Ordering::SeqCst);
            }
        }
    }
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

/// 前端响应主窗口释放握手：drafts_saved 必填；true 才销毁窗口，false 退回隐藏保住草稿。
#[tauri::command]
pub fn acknowledge_window_release(
    drafts_saved: bool,
    state: State<'_, MainWindowLifecycleState>,
) -> bool {
    state.acknowledge_release(drafts_saved)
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
#[path = "main_window_tests.rs"]
mod tests;
