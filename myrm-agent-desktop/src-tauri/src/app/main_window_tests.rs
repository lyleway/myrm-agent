use super::{
    capture_route_url, emit_to_main_or_queue, ensure_main_window,
    keeps_client_alive_for_window_release, release_decision_from_ack, requires_draft_handshake,
    restored_route_url, show_main_window_with_event, take_destroyed_release,
    MainWindowLifecycleState, PendingDesktopEvent, ReleaseDecision,
};
use crate::runtime::ProductOrigin;
use std::sync::atomic::Ordering;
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
    state.release_in_progress.store(true, Ordering::SeqCst);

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

    assert!(state.acknowledge_release(true));
    assert_eq!(rx.blocking_recv(), Ok(ReleaseDecision::Destroy));
    assert!(!state.acknowledge_release(true));
}

#[test]
fn failed_draft_save_keeps_window_hidden_and_cancels_release_state() {
    let state = MainWindowLifecycleState::new();
    state.release_in_progress.store(true, Ordering::SeqCst);
    state.remember_route(Some("/settings/account".to_string()));
    let (tx, rx) = tokio::sync::oneshot::channel();
    *state.draft_ack.lock().expect("ack lock") = Some(tx);

    assert!(state.acknowledge_release(false));
    assert_eq!(rx.blocking_recv(), Ok(ReleaseDecision::KeepHidden));
    assert!(!state.acknowledge_release(false));

    state.cancel_release();
    assert!(!state.release_in_progress.load(Ordering::SeqCst));
    assert!(!state.main_released.load(Ordering::SeqCst));
    assert!(state.take_route().is_none());
}

#[test]
fn shell_pages_skip_the_draft_handshake() {
    let origin = ProductOrigin::new(3777);
    let tauri_shell: tauri::Url = "tauri://localhost/?startup_error=boom"
        .parse()
        .expect("url");
    let windows_shell: tauri::Url = "http://tauri.localhost/".parse().expect("url");

    assert!(!requires_draft_handshake(Some(&tauri_shell), Some(&origin)));
    assert!(!requires_draft_handshake(
        Some(&windows_shell),
        Some(&origin)
    ));
}

#[test]
fn product_origin_pages_require_the_draft_handshake() {
    let origin = ProductOrigin::new(3777);
    let product: tauri::Url = "http://127.0.0.1:3777/settings/account?tab=security"
        .parse()
        .expect("url");

    assert!(requires_draft_handshake(Some(&product), Some(&origin)));
}

#[test]
fn unreadable_url_or_missing_origin_fails_closed_to_handshake() {
    let origin = ProductOrigin::new(3777);
    let product: tauri::Url = "http://127.0.0.1:3777/".parse().expect("url");
    let shell: tauri::Url = "tauri://localhost/".parse().expect("url");

    assert!(requires_draft_handshake(None, Some(&origin)));
    assert!(requires_draft_handshake(Some(&product), None));
    assert!(requires_draft_handshake(Some(&shell), None));
}

#[test]
fn missing_release_acknowledgement_fails_closed_to_keep_hidden() {
    assert_eq!(release_decision_from_ack(None), ReleaseDecision::KeepHidden);
    assert_eq!(
        release_decision_from_ack(Some(ReleaseDecision::Destroy)),
        ReleaseDecision::Destroy
    );
    assert_eq!(
        release_decision_from_ack(Some(ReleaseDecision::KeepHidden)),
        ReleaseDecision::KeepHidden
    );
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
