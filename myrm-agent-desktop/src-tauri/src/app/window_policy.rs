//! 应用级窗口策略：窗口被要求关闭、被销毁时，应用该做什么（纯决策，不触碰窗口）。
//!
//! [INPUT]
//! - 窗口标签、「关闭到托盘」设置值与应用窗口的现状（由 `app::setup` 的窗口事件处理传入；本文件不依赖窗口句柄与应用状态）
//!
//! [OUTPUT]
//! - CloseAction: 窗口收到关闭请求时的处置（`ReleaseToTray` 保存草稿后销毁主窗口、应用留在托盘 /
//!   `HideApp` 藏起有托盘项的应用窗口 / `ConfirmQuit` 拦下关闭并走退出确认 / `Proceed` 放行）
//! - AppWindows: 应用窗口的现状（该窗口的应用有无托盘项、一共开着几个应用窗口）
//! - on_close_requested: 按窗口标签、「关闭到托盘」设置与应用窗口现状给出处置
//! - DestroyedAction / on_window_destroyed: 主窗口销毁时是保留客户端（释放窗口）还是退出客户端
//! - is_user_window: 窗口是否是用户还在用的从属窗口（会话窗与已安装应用的窗口）
//! - drops_dock_icon: 主窗口藏进托盘后，macOS 是否该退成 Accessory（Dock 图标消失）
//!
//! [POS]
//! 「关闭到托盘」只承诺主窗口：设置文案说保存草稿并释放窗口，应用在后台继续运行。
//! 会话窗、宠物层、应用窗、帷幕与审批高亮都是按需建、用完即销的从属窗口，被关闭就是被关闭——
//! 若被拦成永不销毁的隐藏窗，会把 macOS 切成 Accessory（主窗口仍开着，Dock 图标却消失）；
//! 若销毁被当作应用退出，会把前后端一并停掉。
//! 唯一的例外是有托盘项的应用窗口：用户授权了它常驻，关闭只是藏起来（主窗口开着时 Dock 图标不受影响），
//! 真正退出走托盘菜单的「退出应用」。
//! 主窗口在「关闭到托盘」关着时的关闭就是退出客户端，应用窗口因此一并消失，所以此时要先走退出确认。
//! 「关闭到托盘」开着时关闭主窗口执行 `ReleaseToTray`：先让页面保存草稿，再销毁主窗口释放 WebView 内存；
//! 应用留在托盘继续运行，本地托管服务不被停掉，托盘再次唤起时重建主窗口。
//! 主窗口释放后 macOS 退成 Accessory 会带走 Dock 图标与 Cmd+Tab 条目：此时若还有会话窗或应用窗开着，
//! 它们仍在屏幕上却没有路回去，所以 Dock 图标留到最后一个这样的窗口消失为止。

use crate::commands::app_surface::artifact_id_of;
use crate::commands::session_window::is_session_label;

const MAIN_WINDOW_LABEL: &str = "main";

/// 窗口收到关闭请求时的处置。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum CloseAction {
    /// 拦截关闭，先让前端保存草稿，再销毁主窗口释放内存；应用与本地托管继续在托盘运行。
    ReleaseToTray,
    /// 拦截关闭，只把有托盘项的应用窗口藏起来。
    HideApp,
    /// 拦截关闭，改走退出确认（确认后才真的退出）。
    ConfirmQuit,
    /// 放行，窗口按系统语义正常销毁。
    Proceed,
}

/// 应用窗口的现状。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) struct AppWindows {
    /// 被要求关闭的这个窗口，它的应用有托盘项。
    pub closing_app_has_tray: bool,
    /// 当前开着的应用窗口数（含藏起来的）。
    pub open: usize,
}

pub(super) fn on_close_requested(
    label: &str,
    close_to_tray: bool,
    app_windows: AppWindows,
) -> CloseAction {
    if label == MAIN_WINDOW_LABEL {
        return match (close_to_tray, app_windows.open) {
            (true, _) => CloseAction::ReleaseToTray,
            (false, 0) => CloseAction::Proceed,
            (false, _) => CloseAction::ConfirmQuit,
        };
    }
    if app_windows.closing_app_has_tray && artifact_id_of(label).is_some() {
        CloseAction::HideApp
    } else {
        CloseAction::Proceed
    }
}

/// 窗口销毁后的客户端去向。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum DestroyedAction {
    /// 保留客户端进程与本地托管；主窗口释放时可从托盘重建。
    KeepRunning,
    /// 退出客户端：走优雅停机并结束进程。
    StopApp,
}

/// 主窗口销毁只有在不是「保存草稿后释放窗口」时才退出客户端；从属窗口销毁从不退出客户端。
pub(super) fn on_window_destroyed(label: &str, released_to_tray: bool) -> DestroyedAction {
    if label == MAIN_WINDOW_LABEL && !released_to_tray {
        DestroyedAction::StopApp
    } else {
        DestroyedAction::KeepRunning
    }
}

/// 用户还在用的从属窗口：会话窗与已安装应用的窗口。宠物层、帷幕与审批高亮是系统叠层，不算。
// 只有 macOS 有 Dock，其他平台没有调用方。
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub(super) fn is_user_window(label: &str) -> bool {
    is_session_label(label) || artifact_id_of(label).is_some()
}

/// 主窗口藏进托盘后，macOS 是否该退成 Accessory（Dock 图标与 Cmd+Tab 条目消失）。
/// 主窗口或任一用户窗口还在用（可见或最小化）时 Dock 图标必须留着，否则这些窗口没有路回去。
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub(super) fn drops_dock_icon(main_in_use: bool, user_windows_in_use: usize) -> bool {
    !main_in_use && user_windows_in_use == 0
}

#[cfg(test)]
mod tests {
    use super::{
        drops_dock_icon, is_user_window, on_close_requested, on_window_destroyed, AppWindows,
        CloseAction, DestroyedAction,
    };

    const SECONDARY_LABELS: [&str; 7] = [
        "pet-surface",
        "session-42",
        "app-7",
        "privacy-curtain-1-0",
        "privacy-curtain-7-2",
        "visual-approval-overlay-0",
        "visual-approval-overlay-31",
    ];

    const NO_APPS: AppWindows = AppWindows {
        closing_app_has_tray: false,
        open: 0,
    };

    fn apps(closing_app_has_tray: bool, open: usize) -> AppWindows {
        AppWindows {
            closing_app_has_tray,
            open,
        }
    }

    #[test]
    fn main_window_releases_to_tray_only_when_the_setting_is_on() {
        assert_eq!(
            on_close_requested("main", true, NO_APPS),
            CloseAction::ReleaseToTray
        );
        assert_eq!(
            on_close_requested("main", false, NO_APPS),
            CloseAction::Proceed
        );
    }

    #[test]
    fn closing_the_main_window_for_good_asks_first_when_app_windows_would_go_with_it() {
        assert_eq!(
            on_close_requested("main", false, apps(false, 2)),
            CloseAction::ConfirmQuit
        );
        // 关闭到托盘开着时主窗口释放到托盘，应用窗口不受影响，不需要确认。
        assert_eq!(
            on_close_requested("main", true, apps(false, 2)),
            CloseAction::ReleaseToTray
        );
    }

    #[test]
    fn closing_a_secondary_window_never_hides_it_into_the_tray() {
        for label in SECONDARY_LABELS {
            for close_to_tray in [true, false] {
                assert_eq!(
                    on_close_requested(label, close_to_tray, NO_APPS),
                    CloseAction::Proceed,
                    "{label} close_to_tray={close_to_tray}"
                );
            }
        }
    }

    #[test]
    fn an_app_window_with_a_tray_item_is_hidden_and_any_other_is_closed() {
        for close_to_tray in [true, false] {
            assert_eq!(
                on_close_requested("app-7", close_to_tray, apps(true, 1)),
                CloseAction::HideApp
            );
            assert_eq!(
                on_close_requested("app-7", close_to_tray, apps(false, 1)),
                CloseAction::Proceed
            );
        }
    }

    #[test]
    fn a_tray_item_never_keeps_a_window_that_is_not_an_app_window_alive() {
        for label in ["session-42", "pet-surface", "privacy-curtain-1-0"] {
            assert_eq!(
                on_close_requested(label, true, apps(true, 1)),
                CloseAction::Proceed,
                "{label}"
            );
        }
    }

    #[test]
    fn only_session_and_app_windows_count_as_windows_the_user_is_using() {
        for label in ["session-42", "app-7"] {
            assert!(is_user_window(label), "{label}");
        }
        for label in [
            "main",
            "pet-surface",
            "privacy-curtain-1-0",
            "visual-approval-overlay-0",
            "session-",
            "app-",
        ] {
            assert!(!is_user_window(label), "{label}");
        }
    }

    #[test]
    fn the_dock_icon_goes_only_when_nothing_the_user_is_using_is_left() {
        assert!(drops_dock_icon(false, 0));
        // 主窗口藏着、会话窗或应用窗还开着：Dock 图标是它们回去的唯一路。
        assert!(!drops_dock_icon(false, 1));
        assert!(!drops_dock_icon(true, 0));
        assert!(!drops_dock_icon(true, 2));
    }

    #[test]
    fn only_destroying_the_main_window_without_release_stops_the_client() {
        assert_eq!(on_window_destroyed("main", false), DestroyedAction::StopApp);
        assert_eq!(
            on_window_destroyed("main", true),
            DestroyedAction::KeepRunning
        );
        for label in SECONDARY_LABELS {
            for released in [true, false] {
                assert_eq!(
                    on_window_destroyed(label, released),
                    DestroyedAction::KeepRunning,
                    "{label} released={released}"
                );
            }
        }
    }
}
