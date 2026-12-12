# utils 模块架构

[INPUT]
- 平台原生 API（CoreGraphics / Win32 / Keychain）

[OUTPUT]
- 锁屏、凭据、隔离修复、OTA pubkey 校验、进程强杀、自定义协议页面原语等系统能力

[POS]
跨平台系统工具封装；由 commands/ IPC 或 app/ 启动期调用。

## 架构概述

跨平台系统能力封装；由 `commands/` 通过 IPC 暴露给前端，或由 `main`/`runtime` 在启动期调用。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `mod.rs` | 聚合 | 子模块声明 | — |
| `screen_lock.rs` | 核心 | 锁屏进程内检测（macOS CoreGraphics 会话字典 FFI；Windows 读输入桌面，打不开一律读作已锁；探测跑不起来时 macOS 与 Linux 读作未锁）与系统确认式锁屏请求；Windows `LockWorkStation` 与 Linux `loginctl lock-session` 的失败各自映射为纯函数（`lock_workstation_outcome`、`loginctl_lock_outcome`），启动失败与非零退出都成为可见的 `ScreenLockError`；这两个映射的单测在 `screen_lock_tests.rs`（经 `#[path]` 挂载，以守 400 行上限） | ✅ |
| `screen_credential.rs` | 核心 | Locked Use 登录密码的平台钥匙串存取：密码经 `security -i` 的 stdin 写入（不进 argv），含控制字符拒收、缺失条目删除幂等与真实钥匙串往返 / 进程列表泄漏回归测试（`--ignored`） | ✅ |
| `data_dir.rs` | 核心 | 数据根目录的唯一解析点：后端启动（传给 `MYRM_DATA_DIR`）、数据迁移、故障恢复作用于同一个目录。`MYRM_DESKTOP_DATA_DIR` 显式指定优先（任何构建）；否则开发构建用独立的 `~/.myrm-desktop-dev` 且不跟随持久化设置（设置文件与已安装的正式版共用），正式版沿用设置值或后端默认 `~/.myrm`；目录被环境变量或开发构建固定时 `ensure_relocatable` 返回错误，设置里的目录迁移不可用 | ✅ |
| `auth.rs` | 核心 | macOS 提权修复隔离属性 | — |
| `quarantine.rs` | 核心 | com.apple.quarantine 扫描与静默修复 | — |
| `updater_safety.rs` | 核心 | 启动期 OTA pubkey 占位符强校验 | ✅ |
| `process_tree.rs` | 核心 | 进程强杀原语：强杀目标及此刻仍挂在它名下的后代（Windows `taskkill /T /F`；POSIX 发信号前先按 `ps` 的父子关系快照后代，再一次 SIGKILL，目标一死后代就被 reparent、之后找不到）；并提供各平台 `ps` 路径 `ps_binary` | ✅ |
| `window_reveal.rs` | 核心 | 把已存在的窗口带到前台（先 `show` 与 `unminimize` 再 `set_focus`；会话窗、应用窗的复用分支共用） | ✅ |
| `ui_locale.rs` | 核心 | 原生界面（确认对话框、应用托盘菜单、退出确认）用的语言判断：先看显式覆盖 `MYRM_UI_LOCALE` / `MYRM_LOCALE`，再看系统界面语言偏好（`sys-locale`：macOS 取系统设置，Windows 取用户界面语言，Unix 取 `LANGUAGE` / `LC_ALL` / `LC_MESSAGES` / `LANG`），取第一个能判断的值，`zh` 开头为中文、`en` 开头为英文，判断不出时用英文。Dock、开始菜单或自启动拉起的应用拿不到终端里的 `LANG`，只读进程环境会让中文系统的用户看到英文原生文案，所以默认取系统语言；前端界面语言是用户在设置里选的，不经此处 | ✅ |
| `protocol_page.rs` | 核心 | 自定义协议页面共用原语：入口 URL（`page_url`，含 Windows `http://<scheme>.localhost` 形态与查询参数）、`html_escape`、不缓存的 `html_response`；帷幕看板页与视觉审批高亮页共用，窗口页不走 `data:` URL 的原因记在模块头 | ✅ |

## 依赖

- `tauri` / 平台原生 API
- 发版流程见 [DESKTOP_RELEASE_SYSTEM.md](../../../DESKTOP_RELEASE_SYSTEM.md)
