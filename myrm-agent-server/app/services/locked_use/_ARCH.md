# services/locked_use/

## 架构概述

Computer Use 会话的屏幕解锁编排：在 macOS 上用 harness 原生探针检测锁屏、临时解锁、会话结束后经同一探针校验回锁，并抑制显示器休眠。含无人值守编排——CU 工具撞上锁屏时按需代解锁（Locked Use 已授权、帷幕有效、静默期满、机前无人（硬件输入空闲）才获取代解锁租约续跑）；租约在帷幕持有期间始终保持（电平语义，非单次脉冲），CU 会话结束且系统确认已回锁后才交还，回锁失败则保留租约、帷幕继续遮盖。帷幕活在桌面壳进程里：壳存活由 `MYRM_SHELL_PID` 判定并折入有效帷幕态，壳崩溃/被强杀后不再代解锁、持租约则立即校验回锁；壳优雅退出时 lifespan 关闭期最先回锁交还；停机预算内没交还完（或被强杀）则由壳在退出前兜底回锁。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包导出 | — |
| `service.py` | 核心 | `MacScreenUnlocker`（`lock_state` / `is_locked` 原生探针：仅 LOCKED 为已锁；`is_verifiably_unlocked`：仅 UNLOCKED 为已解锁 / `user_present` 在场探针：硬件输入空闲不足 `PRESENCE_IDLE_THRESHOLD_SECONDS`（15 s）或探测未知即视为人在机前 / `get_password` 经 `security -g` 带标记输出逐字节还原密码 / `unlock` → `UnlockAttemptOutcome` 持锁串行：已 UNLOCKED 为 `already_unlocked`，LOCKED 且无人则键入，UNKNOWN/SLEEPING 为 `skipped_ambiguous_lock_state`；键入后须 `is_verifiably_unlocked`；键入序列为「唤醒（caffeinate）→ 双判据 `screen_requires_authentication`（会话标志 ∧ 内核 `IOConsoleLocked`，假则零钥匙串读取零键入、唤醒窗口内自开记 `SUCCESS` 否则 `STILL_LOCKED` 计入上限）→ 密码（osascript stdin）→ 回车」/ `relock_verified` 回锁校验 / `ensure_locked`）、`release_unlock_lease`（确认已锁才清租约位）；解锁只由 `unattended.py` 的 watcher 发起，本文件不含自发解锁入口 | ✅ |
| `unattended.py` | 核心 | 无人值守编排。**按需获取**：`attach_desktop_session` 把 CU 会话接入帷幕（经 harness `exclude_capture_windows` 交出帷幕窗口 title 作截图排除，后端链由 harness 解析，macOS 上通道缺失记 WARNING、Linux 无此通道属设计内降级；外加 harness `ScreenUnlockCallback`），Guardian 撞上锁屏才回调 `unlock_screen_on_demand`（纯文本任务不触碰屏幕）；五条件齐备（Locked Use 已授权 `locked_use_enabled()` — runtime 文件优先、env 兜底、帷幕有效、静默期满、重试未超限、机前无人则整次放弃——不置租约位、不计失败、不键入）才先置租约位再代解锁，Guardian 重探测放行；获取单飞（并发调用共享一次键入）、有界等待（20s，超时/调用方取消只放弃等待、获取照常收尾）、仅 watcher 运行时受理、与交还经 `_lease_guard` 串行。**watcher（5s tick）监护**：CU 会话结束时校验回锁后交还（失败按 60s 冷却重试）；帷幕被撤或屏幕被外部锁定即作废租约；用户亲自解锁重置失败计数；启动时接管上一进程遗留的租约位（含壳已失联的遗留）；壳失联时持租约不等会话结束立即校验回锁（失败同样冷却重试）、未持租约不再代解锁；状态桥读不出时不遗忘已持租约（壳存活由 `shell_alive` 判定，主人撤帷幕只在有报告时判定；未持租约且读不出则不授予、不探测）；`stop_unattended_curtain_watcher` 供 lifespan 关闭期最先停 watcher、等在途获取走完再回锁交还 | ✅ |
| `curtain_bridge.py` | 核心 | 帷幕状态桥：`curtain_state.json` 读写（server 只写租约位，电平语义，整文件原子替换；读与读-改-写的读取经 `bridge_io` 对替换窗口重试；读到缺失、损坏或不是 JSON 对象的文档一律降级为 `None`（读不出 ≠ 没有租约；持租约的 watcher 另判））、`desktop_runtime.json` 离席授权只读、`locked_use_enabled()`（runtime 优先 / env 兜底；runtime 路径已注入却读不出或没有可用值，按未授权处理、不回落 env）、`curtain_status_payload` 对外载荷、`EXCLUDED_CAPTURE_TITLES`（与 Tauri 帷幕窗口 title 的跨进程契约）；`shell_alive`（`MYRM_SHELL_PID` 指向的进程存在、非僵尸且不晚于本进程创建——PID 被无关新进程复用即判失联；缺失/非法 fail-closed）折入有效帷幕态 `active`（文件 active ∧ 壳存活），代解锁授权 / 目标评估截图授权 / 手机端「屏幕已保护」徽标三个消费方读到的都是真实遮蔽状态 | ✅ |
| `bridge_io.py` | 核心 | 状态桥文件原语：`read_text_retrying`（`FileNotFoundError` / `PermissionError` 重试）、`replace_retrying`（`os.replace` 的 `PermissionError` 重试），预算 `IO_ATTEMPTS`=10 × `IO_RETRY_PAUSE_SECONDS`=10 ms（与 Tauri `privacy_curtain_state_io` 同值，由契约测试钉死）。Windows 上读者撞上对方整文件替换会短暂读到「不存在 / 拒绝访问」，重试后即得完整文档，耗尽预算仍不存在才算缺失；只在出错时睡眠、仅依赖标准库（壳侧跨进程测试按路径直接加载本文件） | ✅ |

## 边界

- 键入前判据 `screen_requires_authentication` 只认两个来源：会话标志与内核 `IOConsoleLocked`，任何读不出的输入都判否（零钥匙串读取、零键入）。不把它改成「先查口令框」（真锁下口令框查找已有反复失败的公开记录，前置门会把键入绑死在不可靠的查找上），也不退化为只看 `CGSSessionScreenLockedTime` 到点（据 XNU 源码它只是内核锁定位的一个分支，漏掉睡眠过渡与未登录两类原因）。
- 不靠阻止屏保或系统锁屏来省掉键入：离席时屏幕必须保持锁定，阻止锁屏等于让已解锁桌面常亮。帷幕同样不开点按或口令接管入口，输入守卫见 `myrm-agent-desktop/src-tauri/src/commands/_ARCH.md`。
- 已知局限：判据在键入前读一次，键入过程中锁定态翻转（宽限到点、或用户自己解锁发生在读取之后、回车之前）不被覆盖，字符一旦送进前台应用不可撤回；`IOConsoleLocked` 的键名、取值与 `ioreg` 输出格式只在一个 macOS 构建上读过，读不到一律判否，后果是代解锁失效而不是误键入。真机键入序列里出现字符落进前台窗口时，把唤醒键与键入拆成两次 `osascript`、键入前再读一次判据。
- 「已验证」只认真机记录：对外页面与 `myrm-agent-harness/src/myrm_agent_harness/toolkits/computer_use/DESKTOP_SYSTEM.md` 的 Known Limits 把解锁与回锁标为已验证之前，必须有真机记录；单测、CI 与代码就位都不算。
- 测试：`tests/services/locked_use/conftest.py` 默认拦住真实回锁键序入口（`MacScreenUnlocker.relock`）与唤醒屏幕的 `caffeinate`，漏打桩的用例在任何平台当场失败；新用例不得让测试进程发出真实锁屏键序或拉起真实唤醒进程，要测键序用 `real_relock`，要测唤醒就对 `subprocess.Popen` 打桩。

## 依赖

- `app.services.infra.sleep_inhibitor` — 显示器休眠抑制
- `myrm_agent_harness.api.security` — `get_default_screen_detector`（macOS Quartz 进程内锁屏探针，锁屏状态的唯一事实来源）、`hid_idle_seconds`（硬件输入空闲秒数，在场判定的唯一事实来源）、`exclude_capture_windows`（遮罩窗截图排除注入点，会话后端链由 harness 自行解析，本模块不触碰其私有属性）
- `myrm_agent_harness.toolkits.computer_use` — `ComputerSession.set_screen_unlock_callback`（Guardian 锁屏按需解锁注入点；harness 只回调不解锁，是否解锁、如何解锁由本模块决定）
- macOS Keychain — CU 解锁凭据
- `MYRM_CURTAIN_STATE_FILE` / `MYRM_DESKTOP_RUNTIME_FILE` — desktop 帷幕与离席授权 runtime 桥文件定位
- `MYRM_SHELL_PID` 环境变量 — desktop 壳进程身份（Tauri `python_backend` 注入；壳崩溃后 server 被 init 收养，`getppid` 不再指向壳）
