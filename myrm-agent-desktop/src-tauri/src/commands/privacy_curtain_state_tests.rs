//! 帷幕状态桥（privacy_curtain_state）的单元测试：文件读写、读-改-写的串行化与广播判据。
//! 作为 privacy_curtain_state 的子模块挂载（见其 `#[path]` 声明），因此可直接测试它的私有函数。

use super::{
    ensure_file, is_announced_change, load_state, load_with, mutate_with, read_serialized,
    store_state, CurtainState,
};
use crate::commands::privacy_curtain_state_io::serialize_stress;
use std::cell::Cell;
use std::io;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

/// 注入错误的测试不需要等待。
const NO_PAUSE: Duration = Duration::ZERO;
/// 真实文件的写入：无错误时重试从不睡眠，这个间隔只在 Windows 出现瞬时拒绝时才花时间。
const BRIEF_PAUSE: Duration = Duration::from_millis(5);
/// 策略禁用锁屏时 `LockWorkStation` 被拒的错误文本（与 `utils::screen_lock` 的输出一致）。
const REFUSED: &str =
    "screen lock operation failed: LockWorkStation was refused (Win32 error 1314)";

#[test]
fn state_defaults_to_inactive() {
    let state = CurtainState::default();
    assert!(!state.active);
    assert!(!state.auto_engaged);
    assert!(!state.pending_auto_unlock);
    assert_eq!(state.last_physical_input_ms, 0);
}

#[test]
fn state_roundtrips_through_camel_case_json() {
    let state = CurtainState {
        active: true,
        auto_engaged: true,
        last_physical_input_ms: 42,
        pending_auto_unlock: true,
        relock_error: Some(REFUSED.to_string()),
    };
    let json = serde_json::to_string(&state).expect("serialize");
    assert!(json.contains("\"active\":true"));
    assert!(json.contains("\"lastPhysicalInputMs\":42"));
    assert!(json.contains(&format!("\"relockError\":\"{REFUSED}\"")));
    let parsed: CurtainState = serde_json::from_str(&json).expect("deserialize");
    assert!(parsed.active && parsed.pending_auto_unlock);
    assert_eq!(parsed.relock_error.as_deref(), Some(REFUSED));
}

#[test]
fn partial_state_json_deserializes_with_defaults() {
    let parsed: CurtainState =
        serde_json::from_str("{\"active\":true}").expect("deserialize partial");
    assert!(parsed.active);
    assert!(!parsed.auto_engaged);
}

#[test]
fn a_stored_state_is_read_back_from_disk() {
    let dir = tempfile::tempdir().expect("tempdir");
    let path = dir.path().join("curtain_state.json");
    let state = CurtainState {
        active: true,
        pending_auto_unlock: true,
        last_physical_input_ms: 7,
        ..CurtainState::default()
    };
    assert!(store_state(&path, &state, BRIEF_PAUSE));

    let loaded = load_state(&path).expect("readable");
    assert!(loaded.active && loaded.pending_auto_unlock);
    assert_eq!(loaded.last_physical_input_ms, 7);
}

/// 没有可用内容（文件不存在 / 不是合法 JSON）是确定的默认状态：下一次写入会把坏文件修好。
#[test]
fn missing_or_invalid_content_is_the_default_state() {
    let dir = tempfile::tempdir().expect("tempdir");
    let path = dir.path().join("curtain_state.json");
    assert!(!load_state(&path).expect("missing file").active);

    std::fs::write(&path, "not json").expect("write");
    assert!(!load_state(&path).expect("invalid json").pending_auto_unlock);
}

/// 状态文件缺失时启动要把它建出来（server 只改已有文件），建出来的是默认状态。
#[test]
fn a_missing_state_file_is_created_with_the_default_state() {
    let dir = tempfile::tempdir().expect("tempdir");
    let path = dir.path().join("curtain_state.json");

    assert!(ensure_file(&path, BRIEF_PAUSE));

    assert!(path.is_file());
    assert_eq!(load_state(&path), Some(CurtainState::default()));
}

/// 回归：已有的状态（含 server 的租约位）读得出来就绝不被默认状态覆盖。
#[test]
fn an_existing_state_file_is_never_overwritten_by_ensure() {
    let dir = tempfile::tempdir().expect("tempdir");
    let path = dir.path().join("curtain_state.json");
    let lease_held = CurtainState {
        last_physical_input_ms: 7,
        pending_auto_unlock: true,
        ..CurtainState::default()
    };
    assert!(store_state(&path, &lease_held, BRIEF_PAUSE));

    assert!(ensure_file(&path, BRIEF_PAUSE));

    assert_eq!(load_state(&path), Some(lease_held));
}

/// 读不到（既非缺失也非有内容）时不写任何东西：不能拿默认状态去赌一个读不出来的真实状态。
#[test]
fn an_unreadable_state_is_left_alone_by_ensure() {
    let dir = tempfile::tempdir().expect("tempdir");
    let path = dir.path().join("curtain_state.json");
    std::fs::create_dir(&path).expect("occupy the target");

    assert!(!ensure_file(&path, BRIEF_PAUSE));

    assert!(path.is_dir());
}

/// 读不到才是未知：不能被当成默认状态。
#[test]
fn an_unreadable_file_is_unknown_not_the_default_state() {
    let unreadable = load_with(
        || Err(io::Error::from(io::ErrorKind::PermissionDenied)),
        NO_PAUSE,
    );
    assert!(unreadable.is_none());
}

/// 回归：读-改-写只改它要改的字段，别的字段（server 的租约位、静默期基准）原样保留。
#[test]
fn a_mutation_keeps_the_fields_it_does_not_touch() {
    let dir = tempfile::tempdir().expect("tempdir");
    let path = dir.path().join("curtain_state.json");
    let lease_held = CurtainState {
        last_physical_input_ms: 7,
        pending_auto_unlock: true,
        ..CurtainState::default()
    };
    assert!(store_state(&path, &lease_held, BRIEF_PAUSE));

    let mutation = mutate_with(
        || load_state(&path),
        |state| store_state(&path, state, BRIEF_PAUSE),
        |state| state.active = true,
    )
    .expect("mutated");

    assert!(mutation.announce && mutation.state.active);
    let stored = load_state(&path).expect("readable");
    assert!(stored.active);
    assert!(
        stored.pending_auto_unlock,
        "the server's lease bit survives"
    );
    assert_eq!(stored.last_physical_input_ms, 7);
}

/// 回归：读不到真实状态时不能拿默认值去覆盖它——不应用修改、不写盘。
#[test]
fn an_unreadable_state_is_never_overwritten() {
    let applied = Cell::new(false);
    let mutation = mutate_with(
        || None,
        |_| panic!("an unreadable state must not be written"),
        |_| applied.set(true),
    );
    assert!(mutation.is_none());
    assert!(!applied.get());
}

#[test]
fn a_mutation_that_did_not_reach_the_disk_reports_nothing() {
    let mutation = mutate_with(
        || Some(CurtainState::default()),
        |_| false,
        |state| state.active = true,
    );
    assert!(mutation.is_none());
}

/// 进程内的读-改-写互相串行化：并发递增不丢更新，共用的临时文件也不会被交错写成撕裂文档。
#[test]
fn concurrent_mutations_lose_no_update() {
    let _serial = serialize_stress();
    const THREADS: u64 = 4;
    const ROUNDS: u64 = 60;
    let dir = tempfile::tempdir().expect("tempdir");
    let path = Arc::new(dir.path().join("curtain_state.json"));

    let workers: Vec<_> = (0..THREADS)
        .map(|_| {
            let path = Arc::clone(&path);
            thread::spawn(move || {
                for _ in 0..ROUNDS {
                    let mutation = mutate_with(
                        || load_state(&path),
                        |state| store_state(&path, state, BRIEF_PAUSE),
                        |state| state.last_physical_input_ms += 1,
                    );
                    assert!(mutation.is_some());
                }
            })
        })
        .collect();
    for worker in workers {
        worker.join().expect("worker");
    }

    let stored = load_state(&path).expect("readable");
    assert_eq!(stored.last_physical_input_ms, THREADS * ROUNDS);
}

/// 回归：读者与写者的整文件替换串行化。Windows 上不串行化的读者偶发得到 NotFound，被读成默认状态
/// （租约位凭空消失）；串行化后读到的永远是某次替换前或后的完整状态，租约位始终置位、计数只增不减。
#[test]
fn a_reader_never_mistakes_a_replacement_for_missing_state() {
    let _serial = serialize_stress();
    const ROUNDS: u64 = 2000;
    let dir = tempfile::tempdir().expect("tempdir");
    let path = Arc::new(dir.path().join("curtain_state.json"));
    let lease_held = CurtainState {
        pending_auto_unlock: true,
        ..CurtainState::default()
    };
    assert!(store_state(&path, &lease_held, BRIEF_PAUSE));

    let stop = Arc::new(AtomicBool::new(false));
    let reader = {
        let (stop, path) = (Arc::clone(&stop), Arc::clone(&path));
        thread::spawn(move || {
            let (mut misread, mut newest) = (0_u32, 0_u64);
            while !stop.load(Ordering::Relaxed) {
                match read_serialized(&path) {
                    Some(state)
                        if state.pending_auto_unlock && state.last_physical_input_ms >= newest =>
                    {
                        newest = state.last_physical_input_ms;
                    }
                    _ => misread += 1,
                }
                // 读者不能把写者饿死在锁外。
                thread::yield_now();
            }
            misread
        })
    };
    for _ in 0..ROUNDS {
        let mutation = mutate_with(
            || load_state(&path),
            |state| store_state(&path, state, BRIEF_PAUSE),
            |state| state.last_physical_input_ms += 1,
        );
        assert!(mutation.is_some());
    }
    stop.store(true, Ordering::Relaxed);

    assert_eq!(
        reader.join().expect("reader"),
        0,
        "the reader saw a state that was never stored"
    );
}

/// 广播判据：开关变化与回锁失败记录的变化都要广播（设置页据此刷新）；
/// 静默期基准与租约位每次物理输入都可能变，不广播（否则设置页对每次输入空转刷新）。
#[test]
fn only_the_curtain_and_its_relock_failure_are_announced() {
    let down = CurtainState::default();
    let up = CurtainState {
        active: true,
        ..CurtainState::default()
    };
    let failed = CurtainState {
        relock_error: Some(REFUSED.to_string()),
        ..up.clone()
    };
    let touched = CurtainState {
        last_physical_input_ms: 9,
        pending_auto_unlock: true,
        ..up.clone()
    };
    assert!(is_announced_change(&down, &up));
    assert!(is_announced_change(&up, &down));
    assert!(
        is_announced_change(&up, &failed),
        "a failed relock reaches the page while the curtain stays up"
    );
    assert!(
        is_announced_change(&failed, &up),
        "a later successful relock clears the failure on the page"
    );
    assert!(!is_announced_change(&up, &touched));
}

/// 回归：回锁失败的原因随变化后的完整状态进入广播负载，设置页读到的就是它。
#[test]
fn a_relock_failure_travels_in_the_announced_state() {
    let mutation = mutate_with(
        || {
            Some(CurtainState {
                active: true,
                ..CurtainState::default()
            })
        },
        |_| true,
        |state| state.record_relock(&Err(REFUSED.to_string())),
    )
    .expect("mutated");

    assert!(mutation.announce);
    assert_eq!(mutation.state.relock_error.as_deref(), Some(REFUSED));
}
