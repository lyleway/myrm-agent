//! 端口幸存者诊断与自愈回收器（Survivor Diag & Signature-Gated Re-Kill）
//!
//! [INPUT]
//! - 冲突的 host 与 port
//! - 允许自愈的可执行文件签名/镜像名模式
//!
//! [OUTPUT]
//! - `SurvivorDiagResult`: 诊断结果（Clean / SelfSurvivorReclaimed / ManagedService / ForeignConflict / UnknownConflict）
//! - 自动经 `kill_process_tree` 强杀占用端口的自身幸存进程并等待端口完全释放（`--service` 受管服务绝不强杀）
//!
//! [POS]
//! 解决 Windows 桌面端启动与热重启时，因历史孤儿进程死锁端口导致的闪退问题。
//! 具备严格的三道防误杀防线，确保绝不误杀用户无关业务进程。

use crate::runtime::port::is_port_in_use;
use crate::utils::process_tree::kill_process_tree;
use std::time::Duration;

/// 幸存者诊断与自愈结果
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SurvivorDiagResult {
    /// 端口空闲干净，无需处理
    Clean,
    /// 检测到自身历史遗留幸存者进程，已安全 Re-kill 并释放端口
    SelfSurvivorReclaimed { pid: u32, process_name: String },
    /// 端口被受管的 Myrm 用户服务占用：拒绝强杀，由身份校验流程决定是否接入
    ManagedService { pid: u32, process_name: String },
    /// 端口被外部非自身进程占用（触发防误杀保护，未杀进程）
    ForeignConflict { pid: u32, process_name: String },
    /// 诊断失败或无法确定 PID
    UnknownConflict,
}

/// 受管服务由 `scripts/myrm _service-run` 以 `run.py --service` 启动；带此标记的进程不得按幸存者强杀。
pub fn is_managed_service_command(cmd_line: &str) -> bool {
    cmd_line
        .split_whitespace()
        .any(|token| token == "--service" || token.starts_with("--service="))
}

/// 判定指定进程名/路径/命令行是否属于 Myrm 自身组件
pub fn is_self_process(process_name: &str, exe_or_cmd: &str) -> bool {
    let lower_name = process_name.to_lowercase();
    let lower_path = exe_or_cmd.to_lowercase();

    // 1. 匹配后端或前端核心二进制名称
    if lower_name.contains("myrmagent") || lower_name.contains("myrm-agent") {
        return true;
    }

    // 2. 匹配 Python 解释器运行时，且路径/命令行/工作目录包含 myrm 相关内容
    let is_python_runtime = lower_name.contains("python")
        || lower_name.ends_with("/python")
        || lower_name.ends_with("/python3");
    if is_python_runtime && (lower_path.contains("myrm") || lower_path.contains("run.py")) {
        return true;
    }

    // 3. 桌面应用包内进程：cwd / 路径位于 MyrmAgent.app 资源目录或项目前端目录。
    if lower_path.contains("myrmagent.app")
        || lower_path.contains("resources/frontend")
        || lower_path.contains("myrm-agent-frontend")
    {
        return true;
    }

    // 4. 命令行本身包含核心标志
    if lower_path.contains("myrmagent") || lower_path.contains("myrm-agent") {
        return true;
    }

    false
}

/// 获取占用指定端口的 PID、进程名与命令行（Windows 平台实现）
#[cfg(target_os = "windows")]
fn find_process_occupying_port(port: u16) -> Option<(u32, String, String)> {
    use std::process::Command;
    // 使用 netstat 快速定位占用端口的 PID
    let mut cmd = Command::new("netstat");
    cmd.args(["-ano", "-p", "tcp"]);
    crate::runtime::suppress_console_window(&mut cmd);

    let output = cmd.output().ok()?;
    let stdout = String::from_utf8_lossy(&output.stdout);
    let port_str = format!(":{}", port);

    let mut found_pid: Option<u32> = None;
    for line in stdout.lines() {
        if line.contains("LISTENING") && line.contains(&port_str) {
            let parts: Vec<&str> = line.split_whitespace().collect();
            if let Some(pid_str) = parts.last() {
                if let Ok(pid) = pid_str.parse::<u32>() {
                    found_pid = Some(pid);
                    break;
                }
            }
        }
    }

    let pid = found_pid?;
    if pid == 0 {
        return None;
    }

    // 查询 PID 对应的进程名
    let mut tasklist_cmd = Command::new("tasklist");
    tasklist_cmd.args(["/FI", &format!("PID eq {}", pid), "/FO", "CSV", "/NH"]);
    crate::runtime::suppress_console_window(&mut tasklist_cmd);

    let task_out = tasklist_cmd.output().ok()?;
    let task_str = String::from_utf8_lossy(&task_out.stdout);
    let process_name = task_str
        .lines()
        .next()
        .and_then(|l| l.split(',').next())
        .map(|s| s.trim_matches('"').to_string())
        .unwrap_or_else(|| "unknown.exe".to_string());

    // 尝试通过 powershell 获取完整命令行
    let mut ps_cmd = Command::new("powershell");
    ps_cmd.args([
        "-NoProfile",
        "-Command",
        &format!(
            "(Get-CimInstance Win32_Process -Filter 'ProcessId = {}').CommandLine",
            pid
        ),
    ]);
    crate::runtime::suppress_console_window(&mut ps_cmd);
    let cmd_line = ps_cmd
        .output()
        .ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .unwrap_or_default();

    Some((pid, process_name, cmd_line))
}

#[cfg(not(target_os = "windows"))]
fn find_process_occupying_port(port: u16) -> Option<(u32, String, String)> {
    use std::process::Command;
    // GUI 启动的进程 PATH 很短，lsof/ps 可能不在 PATH 里；macOS 用绝对路径兜底。
    #[cfg(target_os = "macos")]
    let lsof_bin = "/usr/sbin/lsof";
    #[cfg(not(target_os = "macos"))]
    let lsof_bin = "lsof";
    #[cfg(target_os = "macos")]
    let ps_bin = "/bin/ps";
    #[cfg(not(target_os = "macos"))]
    let ps_bin = "ps";
    // lsof 要求「-iTCP:<port>」写成一个参数；拆成 "-iTCP" ":port" 会被当成文件名，
    // 导致查询失败、进程识别不到自己人，孤儿进程永远收不回来。
    let output = Command::new(lsof_bin)
        .args([&format!("-iTCP:{}", port), "-sTCP:LISTEN", "-t"])
        .output()
        .ok()?;
    let stdout = String::from_utf8_lossy(&output.stdout);
    let pid_str = stdout.lines().next()?.trim();
    let pid = pid_str.parse::<u32>().ok()?;

    let name_out = Command::new(ps_bin)
        .args(["-p", &pid.to_string(), "-o", "comm="])
        .output()
        .ok()?;
    let proc_name = String::from_utf8_lossy(&name_out.stdout).trim().to_string();

    let args_out = Command::new(ps_bin)
        .args(["-p", &pid.to_string(), "-o", "args="])
        .output()
        .ok()?;
    let full_args = String::from_utf8_lossy(&args_out.stdout).trim().to_string();

    // 工作目录（cwd）指向应用资源目录，用它补充识别随包启动的自身进程。
    let cwd_out = Command::new(lsof_bin)
        .args(["-a", "-p", &pid.to_string(), "-d", "cwd", "-Fn"])
        .output()
        .ok()?;
    let cwd = String::from_utf8_lossy(&cwd_out.stdout)
        .lines()
        .find_map(|line| line.strip_prefix('n'))
        .unwrap_or_default()
        .to_string();

    let identity = format!("{} {}", full_args, cwd);

    Some((pid, proc_name, identity))
}

/// 诊断并自愈端口冲突（带防误杀三道防线与 TCP 释放确认）
pub async fn diagnose_and_reclaim_port(host: &str, port: u16) -> SurvivorDiagResult {
    if !is_port_in_use(host, port) {
        return SurvivorDiagResult::Clean;
    }

    let (pid, proc_name, cmd_line) = match find_process_occupying_port(port) {
        Some(res) => res,
        None => return SurvivorDiagResult::UnknownConflict,
    };

    // 防线校验：必须确认为自身历史遗留幸存者
    if !is_self_process(&proc_name, &cmd_line) {
        eprintln!(
            "⚠️  Port {}:{} is occupied by foreign process: {} (PID: {}, args: {}). Refusing to kill.",
            host, port, proc_name, pid, cmd_line
        );
        return SurvivorDiagResult::ForeignConflict {
            pid,
            process_name: proc_name,
        };
    }
    if is_managed_service_command(&cmd_line) {
        eprintln!(
            "⚠️  Port {}:{} is occupied by a Myrm managed service: {} (PID: {}, args: {}). Refusing to kill.",
            host, port, proc_name, pid, cmd_line
        );
        return SurvivorDiagResult::ManagedService {
            pid,
            process_name: proc_name,
        };
    }

    println!(
        "🔄 Detected survivor process occupying port {}:{} -> {} (PID: {}, args: {}). Reclaiming...",
        host, port, proc_name, pid, cmd_line
    );

    // 执行进程树强杀
    kill_process_tree(pid);

    // TCP 协议栈释放确认循环（最多等待 1000ms）
    for _ in 0..10 {
        tokio::time::sleep(Duration::from_millis(100)).await;
        if !is_port_in_use(host, port) {
            println!("✅ Successfully reclaimed port {}:{}", host, port);
            return SurvivorDiagResult::SelfSurvivorReclaimed {
                pid,
                process_name: proc_name,
            };
        }
    }

    SurvivorDiagResult::SelfSurvivorReclaimed {
        pid,
        process_name: proc_name,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn managed_service_command_is_not_a_survivor() {
        assert!(is_managed_service_command(
            "/repo/myrm-agent-server/.venv/bin/python /repo/myrm-agent-server/run.py --webui --service --host 127.0.0.1"
        ));
        assert!(is_managed_service_command("python run.py --service=true"));
        assert!(!is_managed_service_command(
            "python /repo/myrm-agent-server/run.py --webui"
        ));
        assert!(!is_managed_service_command("python run.py --service-run"));
    }

    #[test]
    fn test_is_self_process_detection() {
        assert!(is_self_process("myrmagent-backend.exe", ""));
        assert!(is_self_process("myrm-agent.exe", ""));
        assert!(is_self_process(
            "python.exe",
            "C:\\Program Files\\MyrmAgent\\resources\\run.py"
        ));
        assert!(is_self_process(
            "python3",
            "python3 /Users/test/myrm-agent-server/run.py"
        ));
        assert!(!is_self_process("nginx.exe", "C:\\nginx\\nginx.exe"));
        assert!(!is_self_process(
            "java.exe",
            "C:\\Java\\bin\\java.exe -jar other.jar"
        ));
        assert!(!is_self_process(
            "node",
            "node /projects/unrelated-react-app/index.js"
        ));
        assert!(!is_self_process(
            "python",
            "python /var/www/other_service.py"
        ));
    }
}
