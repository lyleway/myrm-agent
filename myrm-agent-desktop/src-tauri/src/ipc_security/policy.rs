use serde::Serialize;
use tauri::ipc::Invoke;

pub(super) const MAIN_WEBVIEW_LABEL: &str = "main";
pub(super) const SESSION_WEBVIEW_PREFIX: &str = "session-";
pub const APP_WEBVIEW_PREFIX: &str = "app-";
pub(super) const PET_SURFACE_WEBVIEW_LABEL: &str = "pet-surface";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CommandRisk {
    ReadOnly,
    Stateful,
    Critical,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DenyMode {
    Reject,
    Drop,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum SurfacePolicy {
    MainOnly,
    MainOrSession,
    /// 命令作用于调用方窗口自身，只有应用窗口能调用。
    AppOnly,
    /// 主窗口与应用窗口能调用；会话窗不能（命令内部再限定应用窗口只能管自己的应用）。
    MainOrApp,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct CommandPolicy {
    surface: SurfacePolicy,
    risk: CommandRisk,
    deny_mode: DenyMode,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DeniedInvoke {
    pub command: String,
    pub webview_label: String,
    pub reason_code: &'static str,
    pub reason: String,
    pub risk: CommandRisk,
    pub deny_mode: DenyMode,
}

#[derive(Debug, Serialize)]
struct InvokeDeniedPayload {
    code: &'static str,
    command: String,
    webview_label: String,
    message: String,
}

fn policy_for_command(command: &str) -> Option<CommandPolicy> {
    let read_only = matches!(
        command,
        "load_system_config"
            | "get_current_mode"
            | "get_setup_token"
            | "check_backend_health"
            | "get_backend_status"
            | "get_remote_follow"
            | "get_updater_safety"
            | "screen_lock_has_password"
            | "screen_lock_platform_support"
            | "privacy_curtain_status"
    );

    let critical = matches!(
        command,
        "fix_quarantine_with_auth"
            | "save_system_config"
            | "reset_system_config"
            | "restart_app"
            | "update_global_shortcut"
            | "start_backend"
            | "stop_backend"
            | "switch_remote_follow"
            | "force_appshot_capture"
            | "migrate_data_dir"
            | "export_local_sqlite"
            | "reveal_app_folder"
            | "screen_lock_store_password"
            | "screen_lock_delete_password"
            | "issue_sensitive_action_ticket"
    );

    let stateful = matches!(
        command,
        "inline_paste_back"
            | "show_visual_approval_overlay"
            | "hide_visual_approval_overlay"
            | "show_pet_surface"
            | "hide_pet_surface"
            | "pet_surface_set_ignore_cursor"
            | "pet_surface_set_focusable"
            | "pet_surface_focus_main_window"
            | "pet_surface_toggle_main_window"
            | "open_session_window"
            | "open_app_window"
            | "close_app_window"
            | "set_app_window_always_on_top"
            | "set_app_window_title"
            | "set_app_tray"
            | "clear_app_tray"
            | "register_app_shortcut"
            | "unregister_app_shortcut"
            | "has_app_launcher"
            | "create_app_launcher"
            | "remove_app_launcher"
            | "set_tray_status"
            | "update_tray_info"
            | "show_privacy_curtain"
            | "hide_privacy_curtain"
            | "curtain_set_texts"
            | "curtain_report_physical_input"
            | "acknowledge_window_release"
            | "take_pending_window_events"
    );

    if !(read_only || critical || stateful) {
        return None;
    }

    let risk = if critical {
        CommandRisk::Critical
    } else if read_only {
        CommandRisk::ReadOnly
    } else {
        CommandRisk::Stateful
    };

    let surface = if matches!(
        command,
        "fix_quarantine_with_auth"
            | "save_system_config"
            | "reset_system_config"
            | "restart_app"
            | "update_global_shortcut"
            | "start_backend"
            | "stop_backend"
            | "switch_remote_follow"
            | "open_session_window"
            | "force_appshot_capture"
            | "migrate_data_dir"
            | "export_local_sqlite"
            | "reveal_app_folder"
            | "issue_sensitive_action_ticket"
            | "show_privacy_curtain"
            | "hide_privacy_curtain"
            | "acknowledge_window_release"
            | "take_pending_window_events"
    ) {
        SurfacePolicy::MainOnly
    } else if matches!(
        command,
        "close_app_window"
            | "set_app_window_always_on_top"
            | "set_app_window_title"
            | "set_app_tray"
            | "clear_app_tray"
            | "register_app_shortcut"
            | "unregister_app_shortcut"
    ) {
        SurfacePolicy::AppOnly
    } else if matches!(
        command,
        "has_app_launcher" | "create_app_launcher" | "remove_app_launcher"
    ) {
        SurfacePolicy::MainOrApp
    } else {
        SurfacePolicy::MainOrSession
    };

    let deny_mode = if command == "set_tray_status" {
        DenyMode::Drop
    } else {
        DenyMode::Reject
    };

    Some(CommandPolicy {
        surface,
        risk,
        deny_mode,
    })
}

pub(super) fn is_main_webview_label(label: &str) -> bool {
    label == MAIN_WEBVIEW_LABEL
}

fn is_session_webview_label(label: &str) -> bool {
    label.starts_with(SESSION_WEBVIEW_PREFIX)
}

fn is_app_webview_label(label: &str) -> bool {
    label.starts_with(APP_WEBVIEW_PREFIX)
}

fn is_pet_surface_webview_label(label: &str) -> bool {
    label == PET_SURFACE_WEBVIEW_LABEL
}

fn is_curtain_webview_label(label: &str) -> bool {
    label.starts_with("privacy-curtain-")
}

pub fn authorize_request(command: &str, webview_label: &str) -> Result<(), DeniedInvoke> {
    let Some(policy) = policy_for_command(command) else {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "unknown_command",
            reason: "IPC command is not in the registered allowlist".to_string(),
            risk: CommandRisk::Critical,
            deny_mode: DenyMode::Reject,
        });
    };

    let is_main = is_main_webview_label(webview_label);
    let is_session = is_session_webview_label(webview_label);
    let is_app = is_app_webview_label(webview_label);

    let is_pet_surface = is_pet_surface_webview_label(webview_label);
    let is_curtain = is_curtain_webview_label(webview_label);

    if !is_main && !is_session && !is_app && !is_pet_surface && !is_curtain {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "untrusted_webview",
            reason: "IPC caller webview is not trusted".to_string(),
            risk: policy.risk,
            deny_mode: policy.deny_mode,
        });
    }

    if matches!(policy.surface, SurfacePolicy::MainOnly) && !is_main {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "main_only_command",
            reason: "IPC command is restricted to main webview".to_string(),
            risk: policy.risk,
            deny_mode: policy.deny_mode,
        });
    }

    if matches!(policy.surface, SurfacePolicy::AppOnly) && !is_app {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "app_only_command",
            reason: "IPC command is restricted to app webviews".to_string(),
            risk: policy.risk,
            deny_mode: policy.deny_mode,
        });
    }

    if matches!(policy.surface, SurfacePolicy::MainOrApp) && !is_main && !is_app {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "main_or_app_command",
            reason: "IPC command is restricted to main and app webviews".to_string(),
            risk: policy.risk,
            deny_mode: policy.deny_mode,
        });
    }

    // 应用窗口承载同一套前端，只读查询随之放行；任何会改变状态的命令一律不给，
    // 它既不开其它窗口，也不碰托盘、审批浮层与宠物层。
    if is_app
        && matches!(policy.surface, SurfacePolicy::MainOrSession)
        && policy.risk != CommandRisk::ReadOnly
    {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "app_window_command_scope",
            reason: "IPC command is not allowed from app webview".to_string(),
            risk: policy.risk,
            deny_mode: policy.deny_mode,
        });
    }

    if is_pet_surface
        && !matches!(
            command,
            "pet_surface_set_ignore_cursor"
                | "pet_surface_set_focusable"
                | "pet_surface_focus_main_window"
                | "pet_surface_toggle_main_window"
        )
    {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "pet_surface_command_scope",
            reason: "IPC command is not allowed from pet surface webview".to_string(),
            risk: policy.risk,
            deny_mode: policy.deny_mode,
        });
    }

    // 帷幕窗 HTML 是唯一非受控前端的调用面：只放行物理输入上报，
    // 其余命令一律拒绝（防注入页面借帷幕窗触达任意 IPC）。
    if is_curtain && command != "curtain_report_physical_input" {
        return Err(DeniedInvoke {
            command: command.to_string(),
            webview_label: webview_label.to_string(),
            reason_code: "curtain_command_scope",
            reason: "IPC command is not allowed from privacy curtain webview".to_string(),
            risk: policy.risk,
            deny_mode: policy.deny_mode,
        });
    }

    Ok(())
}

pub fn authorize_invoke(invoke: &Invoke) -> Result<(), DeniedInvoke> {
    let command = invoke.message.command();
    let webview_label = invoke.message.webview_ref().label();
    authorize_request(command, webview_label)
}

fn audit_denied(denied: &DeniedInvoke) {
    eprintln!(
        "[ipc-security] deny command={} webview={} reason={} risk={:?} mode={:?}",
        denied.command, denied.webview_label, denied.reason_code, denied.risk, denied.deny_mode
    );
}

pub fn handle_denied_invoke(invoke: Invoke, denied: DeniedInvoke) {
    audit_denied(&denied);
    match denied.deny_mode {
        DenyMode::Drop => {
            invoke.resolver.resolve(());
        }
        DenyMode::Reject => {
            invoke.resolver.reject(InvokeDeniedPayload {
                code: denied.reason_code,
                command: denied.command,
                webview_label: denied.webview_label,
                message: denied.reason,
            });
        }
    }
}
