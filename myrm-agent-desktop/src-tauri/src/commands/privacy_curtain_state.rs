//! 帷幕状态桥：Tauri 帷幕状态机与 server 无人值守 watcher 共享的 `curtain_state.json`。
//!
//! [INPUT]
//! - tauri AppHandle (POS: app data 目录 / `curtain:state-changed` 事件)
//! - commands::privacy_curtain_state_io (POS: 带重试的读取与原子整文件替换)
//!
//! [OUTPUT]
//! - CurtainState: 文件桥状态结构（帷幕拉起 / 自动拉起 / 最近物理输入 / 代解锁租约电平 / 最近回锁失败原因）
//! - try_read_state: 读状态（与进程内写者串行化）；读不到（瞬时错误重试耗尽）返回 None，由调用方决定怎么办
//! - ensure_state_file: 状态文件不存在时落一份默认状态（启动时调用，确认缺失已付满重试预算）
//! - mutate_state: 读-改-写；读不到或写不进去时返回 false 且不写任何东西（帷幕开关或回锁失败记录变化时广播 `curtain:state-changed`）
//! - reset_state: 整文件重置为全清状态（启动清理在读不到时的唯一出路）
//! - CURTAIN_STATE_FILE: 状态文件名（经 MYRM_CURTAIN_STATE_FILE 交给 server 定位）
//!
//! [POS]
//! 帷幕状态桥，`curtain_state.json` 的 Tauri 侧唯一读写入口。「读不到」与「没有状态」是两回事：
//! 文件不存在或内容无效 = 默认状态；瞬时错误重试耗尽 = 未知。读-改-写在未知时放弃本次写入
//! （与 server 侧 `_write_pending_flag` 同一立场），绝不拿默认值覆盖一个读不出来的真实状态——
//! 那会清掉 server 的租约位与静默期基准，让帷幕在 server 仍在代为操作时提前放行。
//! 进程内对状态文件的读、读-改-写与重置共用一把锁：Windows 上读者恰撞整文件替换会得到 NotFound，
//! 而 NotFound 在这里意味着「没有状态」，不串行化的读者会把真实状态读成默认状态。
//! 跨进程无文件锁（server 的 `os.replace` 同样会让本进程的读者得到 NotFound，Windows CI 压力实测），
//! 由 `read_document` 对 NotFound 的重试兜住：撞上替换的读者重试后读到替换后的完整状态，
//! 重试耗尽仍不存在才是「没有状态」。因此状态文件在启动时就建出来（`ensure_state_file`）：
//! server 的读-改-写以文件存在为前提（缺失即放弃，拿不到租约），缺失读也每次都付满重试预算。
//! 并发写入以后写者为准：被覆盖的租约清除
//! 只让帷幕多保持（安全方向），被覆盖的租约置位会让帷幕提前放行，窗口仅限两侧同一毫秒写盘。

use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};
use std::time::Duration;

use tauri::{AppHandle, Emitter, Manager, Runtime};

use crate::commands::privacy_curtain_state_io::{
    read_document, replace_document, Document, IO_RETRY_PAUSE,
};

/// 帷幕状态桥文件名（server 侧经 MYRM_CURTAIN_STATE_FILE 环境变量定位）。
pub const CURTAIN_STATE_FILE: &str = "curtain_state.json";

/// 进程内对状态文件的全部访问串行化。写者共用同一个临时文件名，交错执行会把写了一半的临时文件换成
/// 正式文件；读者进锁则保证不会撞上写者的整文件替换（见模块说明）。
static STATE_LOCK: Mutex<()> = Mutex::new(());

/// 文件桥状态：server 无人值守 watcher 与 Tauri 帷幕状态机的共享事实。
#[derive(Debug, Clone, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct CurtainState {
    /// 帷幕当前拉起。
    pub active: bool,
    /// 由锁屏 watcher 自动拉起（区别于手动拉起；解锁时仅 auto 帷幕自动收起）。
    pub auto_engaged: bool,
    /// 最近一次帷幕上物理输入的时间戳（server 静默期判定基准）。
    pub last_physical_input_ms: u64,
    /// 服务端代解锁租约（**电平**，服务端持有期间保持置位）：
    /// 置位时桌面壳持续遮蔽屏幕，仅在服务端确认回锁后清除；
    /// 若服务端中途退出，置位保持 → 帷幕保持（安全方向）。
    pub pending_auto_unlock: bool,
    /// 最近一次回锁失败的原因（`None` = 最近一次回锁成功或尚无回锁）。设置页据此提示「屏幕仍未锁定」；
    /// 只在帷幕拉起期间有意义，收起帷幕时清除（见 privacy_curtain_state_changes.rs）。
    pub relock_error: Option<String>,
}

/// `None` = 读不到；文件不存在或内容无效（含不是合法 JSON）= 默认状态。
fn load_with(read: impl FnMut() -> io::Result<String>, pause: Duration) -> Option<CurtainState> {
    match read_document(read, pause) {
        Document::Text(text) => Some(serde_json::from_str(&text).unwrap_or_default()),
        Document::Empty => Some(CurtainState::default()),
        Document::Unreadable => None,
    }
}

fn load_state(path: &Path) -> Option<CurtainState> {
    load_with(|| fs::read_to_string(path), IO_RETRY_PAUSE)
}

/// 确认文件不存在才落默认状态，绝不覆盖读得出来的状态。返回此刻文件里是否有可用状态。
/// 缺失由 `read_document` 的重试确认，撞上 server 替换窗口的 NotFound 不会被当成缺失。
fn ensure_file(path: &Path, pause: Duration) -> bool {
    let _serial = STATE_LOCK.lock().unwrap_or_else(PoisonError::into_inner);
    match read_document(|| fs::read_to_string(path), pause) {
        Document::Text(_) => true,
        Document::Empty => store_state(path, &CurtainState::default(), pause),
        Document::Unreadable => false,
    }
}

/// 返回是否真的落盘。
fn store_state(path: &Path, state: &CurtainState, pause: Duration) -> bool {
    serde_json::to_string_pretty(state).is_ok_and(|content| replace_document(path, &content, pause))
}

/// 一次落盘成功的读-改-写：`announce` 为真时需要广播 `curtain:state-changed`，`state` 即广播负载。
struct Mutation {
    announce: bool,
    state: CurtainState,
}

/// 广播判据：帷幕开关与回锁失败记录是设置页据以刷新的事实。静默期基准与租约位不在其内：
/// 每次物理输入都会推进静默期基准，广播它只会让设置页空转刷新。
fn is_announced_change(before: &CurtainState, after: &CurtainState) -> bool {
    before.active != after.active || before.relock_error != after.relock_error
}

/// 读-改-写的核心：读不到（`load` 返回 None）时既不应用修改也不写盘。
fn mutate_with(
    load: impl FnOnce() -> Option<CurtainState>,
    store: impl FnOnce(&CurtainState) -> bool,
    apply: impl FnOnce(&mut CurtainState),
) -> Option<Mutation> {
    let _serial = STATE_LOCK.lock().unwrap_or_else(PoisonError::into_inner);
    let mut state = load()?;
    let before = state.clone();
    apply(&mut state);
    let announce = is_announced_change(&before, &state);
    store(&state).then_some(Mutation { announce, state })
}

fn state_path<R: Runtime>(app: &AppHandle<R>) -> PathBuf {
    app.path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join(CURTAIN_STATE_FILE)
}

/// 与进程内的写者串行化的读取：只会看到某次替换之前或之后的完整状态。
fn read_serialized(path: &Path) -> Option<CurtainState> {
    let _serial = STATE_LOCK.lock().unwrap_or_else(PoisonError::into_inner);
    load_state(path)
}

/// 启动时保证状态文件存在：server 只改已有文件，从不创建它。返回 `false` = 读不到或没能落盘。
pub(crate) fn ensure_state_file(app: &AppHandle) -> bool {
    ensure_file(&state_path(app), IO_RETRY_PAUSE)
}

/// 读状态。`None` = 读不到：调用方不能把它当成「没有状态」去决策或写回。
/// 对运行时泛型：页面自定义协议的注册同样对 `Runtime` 泛型（`app/chain.rs`）。
pub(crate) fn try_read_state<R: Runtime>(app: &AppHandle<R>) -> Option<CurtainState> {
    read_serialized(&state_path(app))
}

/// 读-改-写。返回 `false` = 状态读不到或没能落盘，此时文件原样保留、不广播事件；
/// 调用方必须决定怎么收敛（报错给用户 / 撤销刚做的副作用 / 下个 tick 重做）。
#[must_use = "false means the state file was left untouched"]
pub(crate) fn mutate_state(app: &AppHandle, apply: impl FnOnce(&mut CurtainState)) -> bool {
    let path = state_path(app);
    let Some(mutation) = mutate_with(
        || load_state(&path),
        |state| store_state(&path, state, IO_RETRY_PAUSE),
        apply,
    ) else {
        return false;
    };
    if mutation.announce {
        let _ = app.emit("curtain:state-changed", mutation.state);
    }
    true
}

/// 整文件重置为全清状态（含静默期基准）。只用于启动清理读不到状态时：新进程里所有声明
/// 按定义都是过期事实，重写文件是持续读不到时唯一能自愈的路径。
pub(crate) fn reset_state(app: &AppHandle) -> bool {
    let path = state_path(app);
    let stored = {
        let _serial = STATE_LOCK.lock().unwrap_or_else(PoisonError::into_inner);
        store_state(&path, &CurtainState::default(), IO_RETRY_PAUSE)
    };
    if stored {
        let _ = app.emit("curtain:state-changed", CurtainState::default());
    }
    stored
}

#[cfg(test)]
#[path = "privacy_curtain_state_tests.rs"]
mod tests;
