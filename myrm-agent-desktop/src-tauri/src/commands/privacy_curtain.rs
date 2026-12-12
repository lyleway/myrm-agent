//! 工位防窥帷幕（Privacy Curtain）——无人值守 CU 任务的屏幕隐私层。
//!
//! 场景：用户离机挂机跑 Computer Use 任务时，锁屏即断 CU、不锁屏则裸奔机密。
//! 帷幕在锁屏触发时自动拉起：每显示器一个全屏置顶黑幕+免扰看板，底层
//! 截图通道被排除（macOS: server 侧 Quartz below-window；Windows: WDA_EXCLUDEFROMCAPTURE），
//! 物理交互立即回锁，AI 会话在帷幕静默期满且机前无人时经文件桥由 server 按需解锁续跑。
//!
//! [INPUT]
//! - tauri AppHandle (POS: 窗口/事件/app data 目录)
//! - utils::screen_lock (POS: 锁屏检测/回锁)
//! - commands::privacy_curtain_state (POS: 帷幕状态桥，curtain_state.json 的 Tauri 侧唯一读写入口)
//! - commands::privacy_curtain_state_changes (POS: 状态的具名迁移：手动拉起 / 交还租约 / 物理输入)
//! - commands::privacy_curtain_transition (POS: 拉起 / 收起帷幕时窗口与状态的固定顺序及其失败收敛)
//! - commands::privacy_curtain_page (POS: 看板页面内容、承载它的自定义协议 URL，以及回锁失败说明的页面脚本)
//! - commands::privacy_curtain_presentation (POS: 跨 Space / 菜单栏覆盖的平台呈现层)
//!
//! [OUTPUT]
//! - show/hide/status/set_texts/report_physical_input IPC（状态读不到或没写进去时 show/hide/status 返回 Err）
//! - curtain:state-changed 事件（由 privacy_curtain_state 在开关或回锁失败记录变化时广播，设置页订阅回显）
//! - audit_result（动作结果入审计，watcher 共用）
//! - relock_outstanding_lease（壳退出前租约仍未交还时的兜底回锁，由 app/lifecycle.rs 调用）
//! - is_curtain_label（窗口 label 是否属于帷幕；`curtain_windows` 据此枚举帷幕窗）
//! - spawn_privacy_curtain_watcher（见 privacy_curtain_watcher.rs）
//!
//! [POS]
//! 帷幕是唯一视觉事实源：watcher 只按锁屏态+auto_engaged/pending 标记流转，
//! 手动帷幕（auto_engaged=false）不受 watcher 干涉，仅显式命令收起。
//! 状态文件读不到或没写进去时从不拿默认值顶替：拉起撤销刚落地的窗口，收起把「补记状态」
//! 留给下个 tick（自动）或用户重试（手动），租约位保持置位（安全方向）。
//! 输入感知=点击可靠（未聚焦窗口收不到键盘，锁屏态键盘落在登录窗无害），
//! 如实以看板文案告知"交互即锁定"。Linux 不支持帷幕（fail-fast），
//! Windows <2004 WDA 失败时降级为不拉帷幕（由 Lock-Screen Guardian 兜底）。
//! 帷幕窗口的生命周期同时托管应用的激活策略（见 privacy_curtain_presentation.rs）：
//! 创建前进入覆盖模式、全部销毁后恢复，二者只在本文件的 deploy/close 两处发生。

use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use tauri::{AppHandle, Manager, WebviewWindowBuilder};

use crate::commands::privacy_curtain_page::{self as page, CurtainTexts};
use crate::commands::privacy_curtain_presentation as presentation;
use crate::commands::privacy_curtain_state::{mutate_state, try_read_state};
use crate::commands::privacy_curtain_transition::{
    raise_curtain, record_release, state_unavailable,
};
use crate::utils::screen_lock;

const CURTAIN_LABEL_PREFIX: &str = "privacy-curtain-";
/// 输入守卫等待系统确认锁定的上限；超时视为锁屏请求未生效。
const LOCK_CONFIRM_TIMEOUT: Duration = Duration::from_secs(2);

pub(crate) fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

pub(crate) fn log_audit(action: &str, success: bool, reason: &str) {
    println!(
        "[AUDIT] privacy_curtain: action={} success={} reason={} ts={}",
        action,
        success,
        reason,
        now_ms()
    );
}

/// 把一次动作的结果记入审计：成功记 `ok_reason`，失败记错误本身。
pub(crate) fn audit_result(action: &str, ok_reason: &str, result: &Result<(), String>) {
    match result {
        Ok(()) => log_audit(action, true, ok_reason),
        Err(reason) => log_audit(action, false, reason),
    }
}

/// 呈现层（激活策略 / 窗口层级）失败不影响帷幕的遮蔽职责：记审计后继续。
fn audit_presentation(action: &str, result: Result<(), String>) {
    if let Err(reason) = result {
        log_audit(action, false, &reason);
    }
}

// ── 帷幕窗口管理 ──────────────────────────────────────────────────

/// 窗口 label 是否属于帷幕（label 前缀的唯一定义处）。
pub(crate) fn is_curtain_label(label: &str) -> bool {
    label.starts_with(CURTAIN_LABEL_PREFIX)
}

/// 帷幕窗的 label：`<前缀><代号>-<显示器序号>`。
fn curtain_label(generation: u64, index: usize) -> String {
    format!("{CURTAIN_LABEL_PREFIX}{generation}-{index}")
}

pub(crate) fn curtain_windows(app: &AppHandle) -> Vec<tauri::WebviewWindow> {
    app.webview_windows()
        .into_iter()
        .filter(|(label, _)| is_curtain_label(label))
        .map(|(_, window)| window)
        .collect()
}

fn destroy_curtain_windows(app: &AppHandle) {
    for window in curtain_windows(app) {
        let _ = window.destroy();
    }
}

/// 收起全部帷幕窗并恢复应用的常规呈现（Dock 图标 / 菜单栏）。
pub(crate) fn close_curtain_windows(app: &AppHandle) {
    destroy_curtain_windows(app);
    audit_presentation("overlay_mode", presentation::leave_overlay_mode(app));
}

/// 把回锁失败状态推给全部已显示的帷幕页；之后新建的页面由协议响应按状态桥渲染。
fn sync_relock_notice(app: &AppHandle, failed: bool) {
    let script = page::relock_notice_script(failed);
    for window in curtain_windows(app) {
        if let Err(error) = window.eval(&script) {
            log_audit("relock_notice", false, &error.to_string());
        }
    }
}

fn apply_capture_exclusion(window: &tauri::WebviewWindow) -> Result<(), String> {
    crate::utils::window_capture_exclusion::apply_capture_exclusion(window)
}

/// 建一扇覆盖单个显示器的帷幕窗。label 带代号：新旧两代窗口在重建期间并存，
/// 同名会在旧窗销毁完成前冲突。
fn build_curtain_window(
    app: &AppHandle,
    generation: u64,
    index: usize,
    monitor: &tauri::Monitor,
    page_url: &tauri::Url,
) -> Result<tauri::WebviewWindow, String> {
    use tauri::{window::Color, WebviewUrl};

    let scale = monitor.scale_factor();
    let size = monitor.size();
    let position = monitor.position();
    let label = curtain_label(generation, index);

    let window =
        WebviewWindowBuilder::new(app, &label, WebviewUrl::CustomProtocol(page_url.clone()))
            .title("Privacy Curtain")
            .always_on_top(true)
            // 用户离机前可能停在他应用的全屏 Space，帷幕必须跟到每个 Space（仅 macOS 有此概念）。
            .visible_on_all_workspaces(cfg!(target_os = "macos"))
            // 页面首帧绘制前窗口底色就是黑的：持租约期间重建时屏幕前有人，不能闪白。
            .background_color(Color(0, 0, 0, 255))
            .decorations(false)
            .skip_taskbar(true)
            .focused(false)
            .visible(true)
            .resizable(false)
            .maximizable(false)
            .minimizable(false)
            .closable(false)
            .inner_size(size.width as f64 / scale, size.height as f64 / scale)
            .position(position.x as f64 / scale, position.y as f64 / scale)
            .build()
            .map_err(|e| e.to_string())?;

    // 抬升失败只会让菜单栏露在帷幕之外，窗口本身仍在遮蔽：记审计而不回滚整次拉起。
    audit_presentation("raise_level", presentation::raise_above_menu_bar(&window));
    // 帷幕必须接收交互（点击→上报→回锁），不能穿透：穿透会让路过者操作底层真实窗口。
    if let Err(reason) = apply_capture_exclusion(&window) {
        // 排除不了截图通道的窗口不能留下：它会把"受保护"的假象带到屏幕上。
        let _ = window.destroy();
        return Err(reason);
    }
    Ok(window)
}

/// 按当前显示器布局重建全部帷幕窗（每显示器一窗）。先建后拆（make-before-break）：
/// 新一代全部建成才销毁旧一代，任一环节失败则撤销新窗、旧窗原样保留——
/// 持租约期间屏幕已解锁，重建的任何空窗期都会让桌面裸露。
pub(crate) fn deploy_curtain_windows(app: &AppHandle) -> Result<(), String> {
    static GENERATION: AtomicU64 = AtomicU64::new(0);

    if cfg!(target_os = "linux") {
        return Err("Privacy curtain is not supported on Linux".to_string());
    }

    let monitors = app.available_monitors().map_err(|e| e.to_string())?;
    if monitors.is_empty() {
        return Err("No monitors available".to_string());
    }

    // 入口 URL 先于任何副作用求值：失败时不碰激活策略与现有窗口。
    let page_url = page::url()?;
    let previous = curtain_windows(app);
    let generation = GENERATION.fetch_add(1, Ordering::Relaxed) + 1;
    // 覆盖模式必须先于建窗生效；重建不经 close_curtain_windows，策略不会来回闪动。
    audit_presentation("overlay_mode", presentation::enter_overlay_mode(app));

    let mut built = Vec::with_capacity(monitors.len());
    for (index, monitor) in monitors.iter().enumerate() {
        match build_curtain_window(app, generation, index, monitor, &page_url) {
            Ok(window) => built.push(window),
            Err(reason) => {
                for window in built {
                    let _ = window.destroy();
                }
                if previous.is_empty() {
                    // 没有旧窗也没有新窗，就不会有人来 close：不能让应用停在覆盖模式。
                    audit_presentation("overlay_mode", presentation::leave_overlay_mode(app));
                }
                return Err(reason);
            }
        }
    }
    for window in previous {
        let _ = window.destroy();
    }
    Ok(())
}

// ── IPC 命令 ──────────────────────────────────────────────────────

/// 手动拉起帷幕（托盘/设置页入口），不受 watcher 干涉，需显式收起。
#[tauri::command]
pub fn show_privacy_curtain(app: AppHandle, texts: Option<CurtainTexts>) -> Result<(), String> {
    if let Some(texts) = texts {
        page::set_texts(texts);
    }
    // 对已在的帷幕重建失败时不能把它撤掉（遮蔽优先）：只撤销本次新建的窗口。
    let already_up = !curtain_windows(&app).is_empty();
    let raised = raise_curtain(
        || deploy_curtain_windows(&app),
        || mutate_state(&app, |state| state.engage_manually(now_ms())),
        || {
            if !already_up {
                close_curtain_windows(&app);
            }
        },
    );
    audit_result("show", "manual engage", &raised);
    raised
}

/// 收起帷幕（托盘/设置页入口）。手动帷幕只能经此命令收起，watcher 不会替它收起。
#[tauri::command]
pub fn hide_privacy_curtain(app: AppHandle) -> Result<(), String> {
    close_curtain_windows(&app);
    let released = record_release(&app);
    audit_result("hide", "manual release", &released);
    released
}

/// 设置页回显的帷幕状态：开关，以及最近一次回锁失败的原因（没有失败时为 `null`）。
#[derive(Debug, serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CurtainStatus {
    pub active: bool,
    pub relock_error: Option<String>,
}

/// 查询帷幕状态（前端看板/设置页回显）。状态读不到时报错而不是谎称「未拉起」。
#[tauri::command]
pub fn privacy_curtain_status(app: AppHandle) -> Result<CurtainStatus, String> {
    try_read_state(&app)
        .map(|state| CurtainStatus {
            active: state.active,
            relock_error: state.relock_error,
        })
        .ok_or_else(state_unavailable)
}

/// 前端按当前 locale 注入看板文案缓存（watcher 自动拉起时无前端调用方在场）。
#[tauri::command]
pub fn curtain_set_texts(texts: CurtainTexts) -> Result<(), String> {
    page::set_texts(texts);
    Ok(())
}

/// 请求系统回锁并等待确认，确认后才交还代解锁租约位：先清位会让 watcher 在锁屏生效前
/// 的 tick 里把解锁态判为用户解锁并收起帷幕（桌面闪现）；锁屏请求被拒时
/// 保留租约位，帷幕继续遮蔽。每次尝试的结果（失败时含错误文本）都进状态报告，设置页据此提示回锁失败；
/// 已显示的帷幕页同步换上失败说明（失败期间不能再声称「任何操作将立即锁定」），成功即换回。
async fn relock_and_release_lease(
    app: &AppHandle,
    action: &str,
    reason: &str,
) -> Result<(), String> {
    let locked = tauri::async_runtime::spawn_blocking(|| {
        screen_lock::lock_screen_confirmed(LOCK_CONFIRM_TIMEOUT)
    })
    .await
    .map_err(|error| error.to_string())?
    .map_err(|error| error.to_string());
    audit_result(action, reason, &locked);
    // 结果与租约交还同一次落盘：只有回锁成功才交还租约位，失败时它保持置位（帷幕继续遮蔽，安全方向）。
    let stored = mutate_state(app, |state| {
        state.record_relock(&locked);
        if locked.is_ok() {
            state.release_lease();
        }
    });
    if locked.is_ok() {
        log_audit("lease_clear", stored, reason);
    } else if !stored {
        log_audit("relock_record", false, reason);
    }
    sync_relock_notice(app, locked.is_err());
    Ok(())
}

/// 壳退出前的兜底回锁：帷幕窗口随进程消失，租约位此时若仍置位，说明 server 没来得及
/// （停机预算内）或没能（被强杀 / 回锁失败）把屏幕交还成已锁状态，桌面会就此无人看管地裸露。
pub(crate) async fn relock_outstanding_lease(app: &AppHandle) {
    let Some(state) = try_read_state(app) else {
        // 读不到就不知道租约是否仍置位：不凭空锁屏打断用户，只留下审计。
        log_audit(
            "relock_on_exit",
            false,
            "curtain state unreadable at shell exit",
        );
        return;
    };
    if !state.pending_auto_unlock {
        return;
    }
    if let Err(reason) =
        relock_and_release_lease(app, "relock_on_exit", "lease outstanding at shell exit").await
    {
        log_audit("relock_on_exit", false, &reason);
    }
}

/// 帷幕上的物理输入上报：更新静默期基准并回锁屏幕。
/// 帷幕输入不穿透到底层窗口，路过者交互唯一效果就是加固锁屏。
#[tauri::command]
pub async fn curtain_report_physical_input(app: AppHandle, source: String) -> Result<(), String> {
    let recorded = mutate_state(&app, |state| state.record_physical_input(now_ms()));
    log_audit("physical_input", recorded, &source);

    // 基准没记下也要回锁：帷幕上的输入下一次会再次上报，而回锁是加固锁屏的安全动作。
    relock_and_release_lease(&app, "relock_on_input", "curtain input guard").await
}

#[cfg(test)]
mod tests {
    use super::{curtain_label, is_curtain_label, CurtainStatus};

    /// The settings card reads `active` and `relockError` from this payload. A renamed key would leave the
    /// card without its failure row while every test on either side of the IPC boundary stays green.
    #[test]
    fn status_payload_carries_the_keys_the_settings_card_reads() {
        let failed = CurtainStatus {
            active: true,
            relock_error: Some("refused".to_string()),
        };
        assert_eq!(
            serde_json::to_value(&failed).expect("the status serializes"),
            serde_json::json!({ "active": true, "relockError": "refused" })
        );
        let healthy = CurtainStatus {
            active: false,
            relock_error: None,
        };
        assert_eq!(
            serde_json::to_value(&healthy).expect("the status serializes"),
            serde_json::json!({ "active": false, "relockError": null })
        );
    }

    /// `curtain_windows` 靠 label 前缀枚举帷幕窗：建窗用的 label 必须永远落在这个前缀下。
    #[test]
    fn every_curtain_window_label_is_recognised_as_a_curtain() {
        for (generation, index) in [(1, 0), (1, 1), (42, 3)] {
            assert!(is_curtain_label(&curtain_label(generation, index)));
        }
    }

    #[test]
    fn the_curtain_predicate_does_not_claim_other_windows() {
        for label in [
            "main",
            "pet-surface",
            "session-42",
            "visual-approval-overlay-1",
        ] {
            assert!(!is_curtain_label(label), "{label}");
        }
    }
}
