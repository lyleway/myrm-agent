# 浏览器自动化系统设计

> 基于 Patchright (Chromium) 与 Camoufox (Firefox) 双引擎的 Agent 友好浏览器自动化方案

---

## 设计目标

1. **Agent 友好**：用浏览器自己分配的元素引用（`aria-ref`，如 `e16`）定位元素。引用绑定到元素本身，而不是它的位置或名字：页面变动后元素还在，引用不变；元素不在了，明确报错（`RefNotFoundError`），绝不会静默点到另一个元素。不需要 CSS 选择器，也不需要模型猜「第几个」，减少 Token 消耗。
2. **高性能**：混合会话降级机制（静态页极速 HTTP 注入）、零拷贝页面复用、一次 `aria_snapshot` 取回含全部 iframe 与开放 Shadow DOM 的整页树、感知哈希截图对比。
3. **高安全**：URL scheme 白名单验证、四层纵深域名过滤（含 Worker 的 HTTP 请求与 `blob:` / `data:` Worker）、加密 Session 存储、审批机制与语义否决（Semantic Veto）。
4. **高可靠**：双引擎反爬机制（Patchright/Camoufox）、智能重试、精细化错误处理。

### 已登录站点与内网访问

产品**不读取**用户 OS 级 Chrome/Edge `History` 或 `Bookmarks` 数据库（无 Agent 工具、无 server 服务）。

| 场景 | 路径 | 层 |
|------|------|-----|
| 复用用户 Chrome 登录态（JIRA、内网等） | Agent 配置 `browser_source=extension` → Extension Bridge **CDP relay**（loopback façade + MV3 debugger 隧道，无需 remote-debugging） | server `services/extension/cdp_relay/` |
| 手动登录后跨会话保持 | `SessionVault` 加密保存 Cookies/Storage；`browser_manage` 保存/恢复 | harness `session/` + server `browser_vault` |
| 找回「跟 Agent 聊过的 URL」 | `memory_search_tool`（corpus=sessions opt-in） | harness memory + server adapter |

Extension Bridge 与 SessionVault 让 Agent 复用已登录会话，且无需读取 OS 浏览器数据库。`web_fetch` 的请求是匿名的、不读保险库：需要登录的页面走浏览器工具（先用 `restore_session` 恢复保存的登录）。

`browser_source=extension` 时，池把用户的浏览器当作 `ExtensionBrowserInstance`：它的上下文不加视口、代理、请求头、UA、仿真、权限与 stealth 覆盖（扩展的 debugger 会拒绝其中一部分，其余会改动用户自己的标签页），页面不空闲留存，会话里关掉的标签页就是在用户浏览器里关掉。Agent 用的上下文只是对标签页的分组，与用户浏览器共享 cookie 与存储，不是独立账号或沙箱。`switch_tab` 只改变 Agent 自己的当前标签页：relay 对 `Page.bringToFront` 只应答不转发，用户的焦点窗口与当前标签页不被拉走，被切到后面的标签页照常可读、可点、可截图。

---

## 系统架构

### 整体架构图

```
┌─────────────────────────────────────────────────────────────┐
│                      LangChain Tools                        │
│  browser_navigate_tool | browser_snapshot_tool | browser_interact_tool    │
│  browser_extract_tool  | browser_manage_tool   | browser_execute_script_tool │
└──────────────────────────┬──────────────────────────────────┘
                           ↓
┌─────────────────────────────────────────────────────────────┐
│                    BrowserSession                           │
│  ┌──────────────┬──────────────┬──────────────┬──────────┐ │
│  │TabController │  Navigator   │SnapshotMgr   │Interactor│ │
│  │  Extractor   │CaptchaCoord? │              │          │ │
│  └──────────────┴──────────────┴──────────────┴──────────┘ │
└──────────────────────────┬──────────────────────────────────┘
                           ↓
┌─────────────────────────────────────────────────────────────┐
│                 GlobalBrowserPool                           │
│  ┌────────────────────────────────────────────────────┐    │
│  │  Context 1    Context 2    Context 3 (多租户隔离)  │    │
│  │    ├─ PagePool (零拷贝复用)                        │    │
│  │    ├─ PagePool                                     │    │
│  │    └─ PagePool                                     │    │
│  └────────────────────────────────────────────────────┘    │
└──────────────────────────┬──────────────────────────────────┘
                           ↓
┌─────────────────────────────────────────────────────────────┐
│                Dual-Engine Abstraction                      │
│  ┌────────────────────┐      ┌─────────────────────────┐    │
│  │ Patchright (Chromium)│      │ Camoufox (Firefox)      │    │
│  │ (Default, Fast)      │      │ (High Stealth, C++)     │    │
│  └────────────────────┘      └─────────────────────────┘    │
└─────────────────────────────────────────────────────────────┘
```

---

## 性能指标总览

| 维度 | 指标 |
|------|------|
| **页面重置** | ~50ms |
| **快照生成（微小变化）** | ~1ms |
| **快照生成（适中变化）** | ~10-20ms |
| **快照生成（大变化）** | ~20ms |
| **截图对比** | ~2ms |
| **Browser 启动鲁棒性** | 自动重试 3 次（指数退避） |

**架构质量指标**：

| 指标 | 状态 |
|------|------|
| 最大文件行数 | 485 行（`session/browser_session_navigation_mixin.py`） |
| 精细化错误处理 | ✅ 13 种异常类型 |
| 智能重试 | ✅ 会话内置导航/代理/CAPTCHA 重试 |
| 生产就绪 | ✅ |

---

## 核心组件

### 1. GlobalBrowserPool - 全局资源池

**职责**：浏览器实例和页面对象的全局管理

**关键技术**：
- **零拷贝页面复用**：通过 CDP 命令快速重置页面（~50ms），避免关闭重建（~300ms）
- **重置策略**（`PagePool.preserve_session`，由 `_make_page_pool` 依据 `BrowserInstance.is_managed` 与是否带属主键 `owner_scoped` 决定）：
  - **Managed 无属主键**（调用方未给 `context_key`，进程内所有这类调用共用一个上下文）：全量 CDP 清理（cookies、storage、cache），让调用方之间互不可见
  - **属主上下文**（调用方显式给出 `context_key`，如 `agent_<id>`、`chat_<id>`）与 **External**（CDP 连接用户 Chrome，`is_managed=False`）：仅 `Page.resetNavigationHistory` + 标签页 `about:blank`，**不**调用 `Network.clearBrowserCookies` / `Storage.clearDataForOrigin`，保留登录态。属主上下文的状态随最后一个会话销毁（`BrowserSession.close()` 的 `destroy_context(only_if_idle=True)`），同一属主的其他在用页面不因复用一个空闲页而丢登录态。属主键之间的隔离依赖部署是单租户的（服务端 `myrm-agent-server/app/config/deploy_identity.py`）：同一部署内的所有会话属于同一个属主；若将来一个部署服务多个用户，属主上下文必须改为按用户分键
- **DevToolsActivePort 自动发现**：AUTO 模式通过 `chrome_discovery.py` 扫描 Chrome/Edge/Chromium/Brave/Canary 的 DevToolsActivePort 文件，自动发现用户本地浏览器的动态 CDP 端口。4 阶段策略：文件扫描 → HTTP probe（完整 CDP API）→ inspect WebSocket path + TCP（`chrome://inspect` 模式）→ 固定端口 9222 HTTP 兜底。
- **Local 可见 fallback**：server 层 `get_browser_launch_options()` 在 Local 模式设 `headless=False`（SaaS 仍默认 headless）
- **多租户隔离**：不同 ContextType（CRAWL / AGENT / STEALTH）使用独立 BrowserContext
- **证书默认校验**：`ContextFactory` 对除扩展上下文之外的每种上下文（CRAWL / AGENT / STEALTH，含接入的 CDP 浏览器里新建的上下文）显式写入 `ignore_https_errors=False`：浏览器会拒绝的证书（自签、过期、主机名不符、根不受信任）让页面加载失败，抛出带 `net::ERR_CERT_*` 的 `BrowserNavigationError`，它的恢复建议只让模型核对域名并如实告知用户，不去找绕过校验的办法。放开校验是运营方的决定：`BrowserConfig.ignore_https_errors`（默认 `False`；服务端由环境变量 `MYRM_BROWSER_IGNORE_HTTPS_ERRORS` 设置）对所有这类上下文生效，池在构造与 `update_proxy_pool` 两处建工厂时都传入它；上下文的创建者仍可经 `context_kwargs` 的 `ignore_https_errors` 单独覆盖。`browser_source=extension` 的用户浏览器不受影响，沿用用户自己的证书设置。证书只由浏览器自己校验：文档与子资源都由浏览器自己加载，驱动进程不取回文档，所以浏览器信任而驱动信任库不认的证书（企业 TLS 检测根、私有 CA）不会让页面丢掉脚本（DOM 增强、隐身、域名白名单的 CSP 与加固），表单 POST 也照常发出（`tests/toolkits/browser/test_script_delivery_integration.py` 用浏览器信任、驱动不信任的证书实测）。
- **智能负载调度**：自动选择负载最低的 Context
- **智能重试**：3次指数退避重试（2s/4s/8s），处理启动失败和网络异常
- **并发安全销毁**：支持 `destroy_context` 显式回收资源，并具备严格的并发安全断言，防止销毁正在使用的页面。不拥有上下文的调用方用 `destroy_context(key, only_if_idle=True)`：上下文仍有页面在用时保留并返回 `False`，不抛异常。
- **会话关闭不拆共享上下文**：自定义智能体的多个对话共用一个上下文（`agent_<id>`）。`BrowserSession.close()` 只在该上下文已无页面在用时才销毁它，否则保留，其他对话的页面不受影响；`restart()` 经 `close()` 关闭并保留上下文键，新浏览器仍落在同一上下文。
- **只发放健康页面**：`PagePool.acquire` 跳过已关闭的页面；复用前的重置受 5 s 预算约束，重置后再用 `probe_alive` 确认页面能回答，失败的页面被有界关闭而不是发放（避免卡死页面把 `create_tab` 堵在池锁里）。`release` 丢弃已关闭的页面，不放回池。
- **取消安全的取页**：`acquire_page` 经 `pool/page_acquisition.py::PageAcquisition` 持有全局并发许可（及已从 `PagePool` 取出的页面），直到页面被计入「在用」（`commit`）才交给 `release_page`；取页途中被取消或失败（冷启动浏览器、创建上下文、重置空闲页、等池锁），许可与已取出的页面原路归还，崩溃处理器已为该页归还许可时不重复归还。全局许可信号量是进程级单例、从不对账，漏一个就永久少一个槽位。唯一的有界残留：创建页面的调用本身被取消时没有页面句柄可归还，该页留在其上下文里，直到上下文销毁。
- **崩溃判定以浏览器为准**：`CrashWatchdog` 的存活探针先问浏览器进程本身（浏览器级 CDP `Browser.getVersion`），应答即视为存活；不应答时再用池内页面求第二意见，两者都不应答才判定崩溃。单页面长时间导航不会被判为浏览器崩溃。Playwright driver 已退出的浏览器是例外：探针抛 `DriverClosedError`，不问页面直接判死（见下一条）。
- **Playwright driver 退出**：driver（Playwright 的 Node 进程）被杀或崩溃后，`browser.is_connected()` 仍为 True、不触发 `disconnected` 事件，此后每个协议调用（含 `page.close()`、`context.close()`、`browser.close()`）都抛出消息为 `<方法>: Connection closed while reading from the driver` 的普通 `Exception`，所以 `is_driver_closed_error` 只能按消息（连同 `__cause__` / `__context__` 链）识别它。没有事件通知池，由几处调用点各自处理：取页撞上它时，`acquire_page` 先让 `CrashWatchdog` 立即巡检一次、踢掉已死的浏览器，再重试一次（第二次失败原样上报，其他失败从不重试）；启动器的启动与 CDP 连接撞上它时丢弃缓存的 driver，下一次尝试换新 driver；工具调用中途撞上它时，那次调用本身仍然失败（错误原样交给模型），`cancel_boundary` 同时把当前标签页换成空白页，下一次调用带重置提示；每 30 s 一次的巡检同样把这样的浏览器判死。浏览器进程本身的处置见「残留进程回收」。
- **关闭后的池永久关闭**：`GlobalBrowserPool.shutdown()` 先把池置为关闭状态，此后 `acquire_page` 与 `warmup` 抛 `BrowserPoolClosedError`，也不再启动生命周期循环。仍持有池的调用方（比应用活得更久的会话）因此只收到这个错误，而不会让浏览器在应用关闭之后又被拉起（真实 Chromium 实测：只清空单例引用时，迟到的 `acquire_page` 仍会拉起一个浏览器进程与后台循环，此后没有任何一方会关闭它们；回归测试 `tests/toolkits/browser/pool/test_closed_pool_real_browser.py`）。`acquire_page` 在取许可前检查一次（关闭的池不会再收回许可，等待只会拖到超时），取到池锁后再检查一次（关闭在持有该锁时关浏览器，排在后面的取页者因此被拒绝，而不是复活一个浏览器）。单例侧：`peek_global_browser_pool()` 只返回已存在的池、从不创建；`shutdown_global_browser_pool()`（30 s 有界）关闭池并忘掉它，没有池时不创建。
- **池主动关闭不算崩溃**：池或会话自己关闭托管浏览器时，先给该实例打上 `expected_close`，随后触发的 `disconnected` 事件按「预期断开」记 INFO、不计崩溃；未经任何一方请求的断开（macOS 真实 Chromium 以 CDP `Browser.crash` 实测）记 WARNING 并计入 `crash_count_browser`。两种断开都会归还该实例持有的许可，并关闭其页面池与上下文（`_close_browser_instance`）。浏览器与页面崩溃不计入域名熔断（熔断器只由导航结果驱动）。
- **页面崩溃只归还在用页面的许可**：页面 `crash` 事件只为调用方持有的页面（属于某个 `PagePool` 的在用集合）归还全局并发许可；空闲在池里的页面、或调用方已 `release_page` 的页面崩溃时不持有许可，处理器直接忽略，既不多还许可，也不留下无人清理的标记。全局许可信号量从不对账，多还一个就永久多放一个并发槽位，所以只有在用页面才归还（macOS 真实 Chromium 实测：并发上限 3 时，空闲页崩溃 3 次后许可数仍为 3）。
- **录制页不回池**：带录像的页面（`page.video` 不为空）归还时直接关闭，不进空闲队列，所以它的录像只属于录它的那次会话，下一个调用者拿不到这个页面。
- **残留进程回收**：池关闭浏览器时先做优雅关闭：该浏览器的各个上下文一起关，再关浏览器本身，每一步最多等 5 s，失败记日志。driver 不答复的关闭不取消，因为 patchright 的取消要等 driver 的答复：等满 5 s 就放着，`shutdown` 接着停 driver，浏览器随之结束（这些期限由替身 driver 的单元测试钉住；客户端不再读 driver 的消息时，每一次关闭都得不到答复，页面带着 driver 未答复的登记关闭就是已知的一种触发，由 `pool/driver_connection_guard.py` 防住，见「开始录制有时限、页面绑定每页一份」）。托管启动的 Chromium 带两个环境变量，各管一种残留：
  - 归属戳（启动方 PID + 启动时间）管「服务进程先死」：启动方退出后残留的浏览器由 Browser Doctor 识别（归属戳可能传到浏览器拉起的应用上，所以还要求进程的名称、可执行文件名或 `argv[0]` 文件名含 `chrom`，否则不算残留），`cleanup_orphan_processes` 先 SIGTERM，3 s 宽限后仍在运行的补 SIGKILL（macOS 实测：驱动被杀后残留的有头 Chromium 收到 SIGTERM 后 20–50 ms 内退出）。
  - driver 令牌（`MYRM_BROWSER_DRIVER`，每个 Playwright driver 一个随机值，driver 被丢弃时换新）管「Playwright driver 先死、服务进程仍在」：driver 被杀后，无头 Chromium 实测自行退出；有头 Chromium 在 macOS 上实测多数次继续运行（约 9/10，偶尔自行退出），此时它的父进程已是 PID 1，没有进程能再关闭它（Linux/Windows 未实测）。启动器丢弃已死的 driver 时、池关闭浏览器遇到 driver 已退出时，都会 SIGKILL 带该令牌的浏览器主进程（`pool/driver_leftovers.py::terminate_driver_browsers`）：命令行含 `--remote-debugging-pipe` 且不含 `--type=`（渲染进程同样带管道标志；所有子进程随主进程退出，不单独发信号）。只有已确认退出的 driver 的令牌会传入，所以正在工作的浏览器不会被碰；读不到命令行或环境的进程跳过，没有 `psutil` 时什么也不做。
  - 读取正被回收的进程时，macOS 上的 psutil 7.2.2 会抛 `SystemError`（giampaolo/psutil#3024，修复尚未发布），该进程按「无法确认」跳过，不会中断扫描或清理（Doctor、令牌扫描与临时 profile 清理相同）。
  - 临时 profile 目录：Playwright 给每个 Chromium 在系统临时目录建一个一次性 profile（`playwright_chromiumdev_profile-<随机后缀>`），只在经 driver 优雅关闭时删除；driver 被杀后无头 Chromium 实测自行退出，目录留下（`pool.shutdown()` 之后同样留下，macOS 实测），没有进程会再清理它。`doctor/profiles.py::cleanup_stale_browser_profiles` 回收这类目录：只处理系统临时目录下属于当前用户的真实目录（符号链接不跟随），且最后修改距今不少于 `max_age_hours`（默认 24 h）；仍有运行进程以 `--user-data-dir` 带着它的目录一律保留（预览与清理一致；按目录名比较，所以 macOS 的 `/var` 与 `/private/var` 两种写法不影响判断；读不到进程表时全部保留）。默认 dry-run：Doctor 的残留检查以 dry-run 报告数量与大小；库本身从不自动调用，真正删除由服务端触发：设置页的 `DELETE /api/v1/health/browser/orphans?confirm=true`，以及服务端维护调度器的 `browser_profile_gc` 任务（启动后 15 分钟首次、之后每 6 小时，`dry_run=False`，在工作线程内执行，保留默认的 24 h 年龄闸）。该任务的设计前提是浏览器与 server 在同一个进程命名空间、profile 目录是一次性目录：沙箱内嵌桌面（浏览器不在 server 的进程表与临时目录里，任务看不到它们，也就回收不到它们的残留）或统一持久化 `user-data-dir`（目录不再一次性、不再泄漏，任务应删除）立项实施时，必须先复审这个任务。
  - 已知边界：Camoufox（独立 driver）与 CDP / 扩展接入的浏览器不带令牌；Camoufox（Firefox）的临时 profile 目录不在清理范围内（未实测其残留行为）；「在用」只读本进程可见的进程表，另一个 PID 命名空间（如共享临时目录的容器）里的浏览器看不到，它超过 24 h 的 profile 会被当作残留；同一次启动建的 `playwright-artifacts-<随机后缀>` 目录平时为空（下载管理器保存之后会丢弃浏览器保管的副本），driver 被杀时同样留下，但不在清理范围内（driver 在下载或追踪进行中被杀时里面可能有数据，未实测）。
- **双引擎热切换**：Camoufox 是可选的隐身引擎（需单独安装浏览器构建，约 1.2 GB）。已安装且当前为托管浏览器时，可在 Chromium (Patchright) 与 Firefox (Camoufox) 之间热切换，可能缓解指纹类拦截（不承诺绕过）。`BrowserSession.restart(engine=Camoufox)` 先做零副作用预检：构建未就绪、或当前是接入的真实浏览器（CDP/扩展）时抛 `EngineUnavailableError`，会话原样保留；预检通过后若启动失败，会话自动回滚到原引擎（Cookie/localStorage 随新上下文迁移，页面不重载）并重抛原始错误，不会留下无法使用的空会话。
- **Camoufox 就绪探针**：`pool/camoufox_availability.py` 复用启动期的解析规则（先 `CAMOUFOX_EXECUTABLE_PATH`，再库内已安装构建），以 `download_if_missing=False` 判断“是否已安装可用构建”，绝不触发库默认的静默下载；启动器、`restart()` 预检与 Doctor 共用同一结论。已安装但无法启动（如缺系统库）不在探针范围内，由启动失败后的回滚兜底；包自身无法导入（导入期会读取内置数据文件）同样以“不可用”原因返回而非抛出。手动安装：包缺失时先安装 `camoufox` 包（`uv add camoufox`），再执行 `camoufox fetch`（约 1.2 GB），离线/沙箱环境用 `CAMOUFOX_EXECUTABLE_PATH` 指向现成构建；Doctor 的 `fix` 与告警日志给出同一份处置说明（`camoufox` 命令随 Python 包提供，包缺失时不存在）。
- **Camoufox 指纹持久化**：通过 `camoufox.utils.launch_options()` 生成完整指纹配置（含 `executable_path`、环境变量中的指纹种子、WebGL 参数等），首次启动时保存到 `_fingerprint_dir/camoufox_fingerprint.json`，后续启动通过 `from_options` 加载，确保同一 Agent 在多次会话中保持一致的设备身份。内置自愈机制：损坏的 JSON 配置文件（如断电导致写入中断）会被自动检测、删除并重新生成，避免永久启动失败。

**核心 API**：
```python
pool = GlobalBrowserPool(max_browsers=5)
await pool.warmup(browsers=2, pages_per_context=5)
page = await pool.acquire_page(ContextType.AGENT)
await pool.release_page(page, ContextType.AGENT)
```

---

### 2. BrowserSession - 会话管理器

**职责**：多 Tab 会话管理，组合各功能组件

**SOLID 设计**：
- **单一职责**：每个组件仅关注一个职责（Tab / 导航 / 快照 / 交互 / 提取）
- **组合优于继承**：BrowserSession 作为聚合根，薄层委托各组件
- **依赖注入**：可选注入 SessionVault 实现加密会话存储。close() 时把 auto_restore_domains 中仍带有 Cookie 的域名会话写回保险库；本会话里保险库曾持有、之后已删除或过期的域名不会被写回；保险库里有删除记录的域名，无论由哪个会话删除，都不被关闭写回，只有显式 `save_session` 会清除记录。

**组件架构**：
```python
BrowserSession (聚合根)
├── TabController         # Tab 生命周期管理
├── Navigator             # 页面导航、历史控制
├── SnapshotManager       # ARIA 快照生成
├── Interactor            # 元素交互
├── Extractor             # 内容提取、截图、PDF
├── SessionVault?         # 加密会话存储（可选，保存与恢复登录）
└── CaptchaCoordinator?   # CAPTCHA 检测与协调（可选，需注入 CaptchaSolver）
```

**核心能力**：
- 20+ 个公开方法覆盖导航、交互、提取、会话管理
- Tab 管理：LRU 驱逐策略（上限 10 个 Tab）+ Origin-based 智能路由（同源 URL 自动复用已有 Tab，避免重复创建）
- 会话管理：AES-256-GCM 加密，30 天 TTL 自动过期
- **自动升级（可选引擎已安装时）**：在导航遇到无法解决的 CAPTCHA (如 Cloudflare) 时，自动从 Chromium 热切换至 Camoufox 并重试，对 Agent 透明；未安装（或当前为接入的真实浏览器）时不升级，返回 `BROWSER_CAMOUFOX_UNAVAILABLE`，引导 Agent 使用 `browser_ask_human_tool` 或换源。通过精细的 `restore_url=False` 控制，避免切换引擎时产生双重导航（Double Navigation）的性能损耗和二次封杀风险。同时支持**状态无缝迁移 (Stateful Seamless Hot-Switching)**，在引擎切换或代理轮换瞬间，自动提取并重新注入 Cookie 和 `localStorage`，确保登录态和会话上下文 100% 不丢失。
- **代理智能轮换与防封自愈**：在底层集成 `is_proxy_error` 与 `is_blocked_response` 检测。遇阻瞬间触发：隔离坏代理至小黑屋 -> `restart()` 无损热替换上下文获取新 IP -> 重新导航。全程对 LLM 透明，0 额外 Token 成本。

---

### 3. RefTable 与增量快照

**职责**：每个标签页一张引用表，记下各次快照给出的引用，模型读到过的元素之后都能直接操作；第二次起的快照只返回变化。

**引用表规则**（`session/ref_table.py`，`BrowserSession.snapshot()` 是它唯一的写入方）：
- **只增不减**：同一文档内，每次快照合并进表。元素消失后它的引用保留，使用时按「元素不在」明确失败（见 §16），不会因为表被整体替换而指向另一个元素。
- **文档变了才清空**：文档身份取自 `performance.timeOrigin`，跳转到新文档才变，页内路由（`pushState`）不变；新文档的引用与旧文档无关，所以清空。
- **只认最近一次快照的浏览器端查找**：浏览器按「最近一次快照」查找引用，只取一块区域（`selector`）或页面上有打开的浮层时，快照没覆盖到的顶层框架（页面本身，不含 iframe）引用暂时查不到，元素本身并没变；`max_depth` 只裁剪文本，浏览器仍认得更深的元素，不受影响。表为每次快照记下它仍能查到的引用；用到查不到的顶层框架引用时，`Interactor` 先让浏览器整页取一次快照（不读文本，`restore_page_refs`），角色和名称没变的元素引用不变，随即查得到，元素没了仍然明确失败。iframe 里的引用不这样处理：框架在原地换了文档后，浏览器会把旧的引用字符串发给新元素，整页取一次反而可能绑到另一个元素上。顶层框架从标签页的第二个页面起也带 `f<序号>` 前缀，iframe 的序号与它不同，所以表按快照根节点的序号认出顶层框架，而不是看引用有没有前缀。
- **被浮层遮住的元素**：被打开的对话框或遮罩盖住的控件从表里取出、单独记为 blocked，直到下一次动作；按它们的引用操作得到 `RefBlockedError`，页面不被触碰。
- **排序**：`ref_order` 按「框架序号，元素序号」排序（`e5` < `e16` < `f1e2`）。

**增量快照**（`session/snapshot_diff.py`）：`diff=True`（默认）时，第二次起逐行比较本次与上次渲染出的文本，只返回变化（算法见 §6）；跳转到新文档后自动回到完整快照。

**性能优化机制**：
- 整页一次取回：主框架、iframe、开放 Shadow DOM 在同一次 `aria_snapshot` 调用里取回，没有逐 Frame 的往返
- 页面侧探测并行：浮层判定、悬停子菜单、文档身份、视口与快照同时发出
- CDP 快速重置：PagePool 使用 CDP 命令重置页面状态
- 感知哈希（dHash）：快速截图对比，零外部依赖

---

### 4. 截图对比系统 - 双重实现

**职责**：提供快速和精确两种截图对比策略

#### 4.1 FastComparator - 快速对比（dHash）

**核心技术**：dHash（Difference Hash）
**性能**：~2ms
**适用场景**：快速检测视觉变化、动画/加载完成检测

```python
def dhash(image, hash_size=8):
    # 1. 灰度化 + 缩放到 9x8
    gray = image.convert("L").resize((hash_size + 1, hash_size))
    # 2. 计算水平梯度（相邻像素差值）
    # 3. 生成 64-bit 哈希
    # 4. 汉明距离计算相似度
    similarity = 1 - (hamming_distance / 64)
```

#### 4.2 AccurateComparator - 精确对比（Canvas API）

**核心技术**：浏览器 Canvas getImageData API
**性能**：~100ms
**适用场景**：调试视觉回归、定位像素级变化

**特性**：
- 隔离页面架构（避免 CSP 干扰）
- Route 拦截（避免 CDP 消息大小限制）
- 红色标记 diff 图生成
- 颜色距离容差（支持抗锯齿）

#### 4.3 LLM 友好性设计

**统一类型系统**：
```python
class ComparisonResult(Protocol):
    @property
    def similarity(self) -> float: ...
    @property
    def is_significant_change(self) -> bool: ...
    @property
    def algorithm(self) -> str: ...
    def to_llm_message(self) -> str: ...
```

**设计理念**：
- **语义清晰**：`strategy='fast'` vs `'accurate'`（而非数字参数）
- **字符串输出**：`to_llm_message()` 返回自然语言描述（而非 JSON）
- **智能判断**：`is_significant_change` 属性自动判断是否需要关注
- **算法透明**：输出中包含算法名称（`dHash` / `Canvas API`）

**使用示例**：
```python
# 方式1：通过工具（LLM 直接调用）
result = await browser_extract_tool(mode="diff_fast", baseline=last_screenshot)
# 输出：
# "✅ SIMILAR (similarity: 0.98, hamming distance: 1/64)
#  Algorithm: dHash (fast perceptual hash)"

result = await browser_extract_tool(mode="diff_accurate", baseline=last_screenshot)
# 输出：
# "❌ CHANGE DETECTED (similarity: 0.85, mismatch: 15.0%)
#  Different pixels: 15000/100000
#  Algorithm: Canvas API + YIQ color space (perceptual comparison)
#  Anti-aliasing detection: Enabled
#  Diff image available (base64, red=difference, yellow=anti-aliasing)"

# 方式2：通过 Python API（内部使用）
from myrm_agent_harness.toolkits.browser import BrowserSession

result = await session.compare_screenshots(baseline, strategy="fast")
# FastComparisonResult(similarity=0.98, hamming_distance=1, ...)

result = await session.compare_screenshots(baseline, strategy="accurate")
# AccurateComparisonResult(similarity=0.85, mismatch_percentage=15.0, diff_image_b64="...", ...)
```

**核心优势**：
- LLM 无需理解复杂参数组合（如 `threshold` 的含义）
- 输出格式友好，直接可理解（SIMILAR / CHANGE DETECTED）
- 算法名称明确，便于 LLM 决策何时使用
- Protocol 设计保证开发者类型安全

---

### 5. ARIA Snapshot - 引用系统

**设计目标**：让 Agent 用浏览器自己给元素的引用（如 `e16`）定位元素，而不是 CSS 选择器、「第几个」或坐标。

**引用是浏览器的，不是我们编的**：`aria_snapshot(mode="ai")` 给树上每个元素一个引用，绑定到元素本身，跨 iframe 与开放 Shadow DOM 都成立。同一个文档里，之后的快照给同一个元素的引用不变；元素被移除后，它的引用定位不到任何东西（超时失败），不会落到另一个元素上。本流水线只解析、筛选、渲染，从不推导或重编号。引用形如 `e16`；前缀 `f<N>` 是框架序号：浏览器按创建顺序给框架编号，标签页第一个页面的顶层框架没有前缀；之后每创建一个 iframe、每导航到一个新页面，序号加一，所以 iframe 里的元素是 `f1e2`，导航之后顶层框架里的元素也会是 `f2e5` 这样；iframe 在原地换文档时序号不变——模型照抄快照里的写法即可。

**架构流程**（`snapshot/aria_acquisition.py::capture_page_snapshot` 是唯一入口）：

```
page.locator(':root').aria_snapshot(mode="ai")     # 一次取回整页，每个元素自带引用
  ↓ parse_aria_text：逐行解析，不转换任何值、不丢任何行
  ↓ 密码框的值与凭据填入过的值先脱敏（按元素引用核对是不是密码框，核对不了按密码处理；页面上取值相同的其他元素一并脱敏）
  ↓ 标记被打开的浮层遮住的控件（[blocked]，不给引用）
  ↓ enhance_aria_tree：按 scope 决定哪些节点可寻址，附上标签与（按需）坐标框
  ↓ render_aria_text：浏览器原生记法渲染；compact / max_depth / max_tokens
(tree: str, refs: dict[str, RefInfo], blocked: dict[str, RefInfo], document: str)
```

浮层判定、悬停子菜单、文档身份、视口与快照并行发出（`asyncio.gather`）。

**不响应的 iframe**：浏览器逐个等 iframe 回答，直到调用超时（默认 10 s，`snapshot/aria_acquisition.py` 的 `_SNAPSHOT_TIMEOUT_MS`；调用方用 `timeout_ms` 给更短的期限）；一个跑着死循环、自己有渲染进程的 iframe 会让整页取树卡满期限，到期后浏览器照常返回其余部分的文本，里面没有它的内容（真实 Chromium 实测：无头与有头模式都在期限到时返回文本）。取树耗时不少于 5 s（`_SLOW_CAPTURE_S`）就记一条 warning（`ARIA capture took …s (limit 10s)`，括号里是这次调用的期限），因为返回的文本本身看不出少了一个 iframe；期限短于 5 s 的调用不会触到这条阈值。页面自己的框架不回答时没有什么可返回的，期限到时报错；崩溃的页面立即报错。server 的接管追踪（`app/api/webui/vnc_routes.py::_capture_page_state`）在用户接管与交还的响应里同步取一次页面状态，只要主框架的文字，所以只等 3 s（`_TRACE_CAPTURE_TIMEOUT_MS`），卡死的 iframe 不会让这两个响应等满 10 s；3 s 内取不到（例如节点极多的页面）时这次接管不写追踪事件，并记一条 warning（带浏览器给出的原因，日志里不加页面 URL）。跨站 iframe 是否有自己的渲染进程取决于浏览器的站点隔离：同进程时 iframe 里的死循环会拖住整个标签页，那是页面卡死，见「卡死页面与 Stop 的恢复」。

**输出示例**（真实页面经本流水线得到，默认 `scope=content`）：

```yaml
- document:
  - main [ref=e3]:
    - heading "Sign in" [level=1] [ref=e4]
    - generic:
      - generic:
        - text: Email
        - textbox "Email" [ref=e7]: alice@example.com
      - generic:
        - text: Password
        - textbox "Password" [ref=e9]: "[PASSWORD HIDDEN]"
      - button "Sign in" [ref=e10]
    - generic [ref=e11] [cursor=pointer]: Delete account
    - iframe:
      - button "Accept all" [ref=f1e2]
```

- 密码框的值，以及 `fill_credential` 写入过的值（登录密码或一次性验证码，不论写进哪个输入框），都被替换为 `[PASSWORD HIDDEN]`；页面上取值相同的其他元素（输入框的明文副本、静态文字）一并替换，其余输入框保留值。遮蔽按整段取值相等判断，不按子串；截图不在遮蔽范围内
- `[cursor=pointer]` 是浏览器标出的「显示指针光标」元素（`div` 做的按钮）：它没有角色，也没有无障碍名称，所以引用表里它的标签取它显示的文字（`Delete account`）
- iframe 里的元素直接挂在 `iframe:` 之下，引用带框架序号前缀
- 没有 `[ref=…]` 的行是当前 `scope` 不分配引用的结构行

**被浮层遮住的控件**：对话框或遮罩打开时，层外的交互控件带 `[blocked]` 前缀且没有引用；先处理浮层。

```yaml
- navigation [ref=e15]:
  - [blocked] link "Home" [cursor=pointer]:
    - /url: "#a"
  - [blocked] button "Menu"
- dialog "Cookies":
  - button "Accept" [ref=e20]
  - button "Reject" [ref=e21]
```

浮层判定在页面侧完成（`snapshot/detector_scripts.py::MODAL_BLOCKING_SCRIPT`）：候选层是 `aria-modal`、`dialog` / `alertdialog` / `<dialog>`，或覆盖 ≥50% 视口的非根元素；它声明为模态且可见中心点命中它，或遮住了层外 ≥50% 的已绘制控件，才算打开的浮层。层内没有任何可用控件时不标记任何元素。

**引用表里的标签**：每个引用记着 `role` 与 `name`。`name` 是元素的标签：有无障碍名称取名称，没有（`div` 做的按钮、`listitem`）取它显示的文字，至多 200 字符；输入框的值不算标签。语义 DOM 审批闸门、diff 的交互元素追踪、失败诊断与 Inspector 都按这个标签认元素。

**三层角色分类**（`snapshot/aria_roles.py`）：
- **INTERACTIVE**（17 种）：button, checkbox, combobox, link, listbox, menuitem, menuitemcheckbox, menuitemradio, option, radio, searchbox, slider, spinbutton, switch, tab, textbox, treeitem；显示指针光标的元素同样算交互元素
- **CONTENT**（21 种）：heading, article, section, region, main, navigation, banner, contentinfo, complementary, cell, gridcell, columnheader, rowheader, listitem, img, figure, term, definition, blockquote, code, note
- **STRUCTURAL**：其余角色（generic, group, list, table 等）

通过 `scope` 参数控制哪些节点可寻址：
- `scope=interactive`：仅交互元素有引用
- `scope=content-only`：仅内容元素有引用
- `scope=content`（`browser_snapshot_tool` 默认）：交互 + 内容元素有引用
- `scope=full`：每个带浏览器引用的节点都有引用

`include_bbox` 打开时，可寻址元素带页面绝对坐标框与 3x3 语义位置（`at top-left` 等），来自浏览器给的 `[box=…]`（视口相对，iframe 内为框相对，换算时以 iframe 元素自己的框为原点）。

---

### 6. 语义感知 Diff

**问题**：整页快照反复发送浪费 Token，而大多数动作只改变页面的一小部分。

**解决方案**：逐行比较两次渲染出的文本。引用是浏览器给元素的句柄，元素还在就不变，所以没变的元素行在两次快照里完全相同，不需要任何归一化；被页面重建的元素是一个新元素，带着新引用出现在变化里。

```python
# 比较渲染后的行（过长的行只比较前 500 个字符，输出仍是原文）
difflib.SequenceMatcher(None, prev_lines, curr_lines)
```

- **完全相同**：先比整页哈希，一致就只回答「没有变化」，不再比较
- **Equal 段折叠**：长于阈值（默认 3 行；传了 `max_tokens` 且超出预算时自适应加大）的 unchanged 段折叠为首尾两行加摘要
- **自适应退回完整快照**：上次至少 10 行、变化至少 6 行且超过上次行数的 60% 时，返回完整快照，而不是一份比原文还难读的 diff

**三段式交互元素追踪**（按引用对照两次快照：引用相同就是同一个元素，标签随文字变了也一样；同角色同名字的多个元素各自分开记）：
```
--- New interactive: e0 (banner "Ad") ---
--- Removed interactive: (button "Delete") ---
--- Unchanged interactive: e1, e2, e3 ---
```

---

### 7. 指针光标元素与 Shadow DOM 穿透

**问题**：许多网页用 `<div onclick>` / `cursor:pointer` 做可点击元素，没有 ARIA 角色；现代 Web Components 又把真实 DOM 封在 Shadow DOM 里。

**解决方案**：用浏览器自己的快照，不另写探针：
1. `aria_snapshot(mode="ai")` 的树本身就穿透 iframe 与开放的 Shadow DOM，每个元素都有引用；`page.locator("aria-ref=…")` 同样跨框、跨影子根定位。
2. 显示指针光标的元素，浏览器在行上标 `[cursor=pointer]`，不论它的角色是什么；`aria_roles.node_category` 把它归为交互元素，所以 `scope=interactive` / `content` 下它有引用、可被点击，标签取它显示的文字。
3. 悬停才出现的子菜单由页面侧探测（`element_detectors.detect_hover_surfaces`），在触发元素那一行末尾补一句 `[hover first: …]`（至多 5 项）。

`Extractor.extract_full_text()` 的 `nodeToMarkdown` 同样递归穿透 `shadowRoot`，文本提取不漏封装在 Web Components 里的内容。

---

### 8. Session Vault - 加密会话存储

**设计目标**：跨会话登录态保持，支持手动登录后保存状态

**加密方案**：
```
AES-256-GCM (AEAD)
  密钥: 256-bit 随机生成，0600 权限存储
  格式: nonce(12) || ciphertext || tag(16)
  明文: JSON(SessionEntry) — cookies + localStorage + 元数据
```

**域名隔离**：
- Cookie domain 匹配（支持 leading dot：`.github.com` → `github.com` 及子域名）
- localStorage 绑定保存时所在页面的 origin（精确匹配）：只有该 origin 的 localStorage 进入会话；缺少绑定的旧会话只恢复 cookie。Cookie 仍按主机名（含子域）匹配。
- 关闭时回写的 localStorage 按绑定的 origin 取值：该 origin 的文档在本上下文中加载过（自恢复注入之后）则取实时值，退出登录后清空也照实回写为空；从未加载过的 origin 保留金库中的副本，不会因为会话只打开了同域的另一个 origin 而被清掉。

**TTL 自动过期**：
- 默认 30 天 TTL（可配置）
- `load()` 时自动检查过期，即时删除
- **删除记录**：`delete` 先在后端登记删除记录（`FileVaultBackend` 的 `.deleted` 标记），再删数据。关闭时的自动写回带 `unless_deleted=True`，有删除记录的域名不被写回，所以一个会话删掉的登录不会被另一个会话的关闭悄悄复活；显式 `save_session` 写入新数据并清除记录。保存、删除与写回的判定在进程内锁与目录上的跨进程锁（POSIX `flock`，`.vault.lock`）下串行，多个 worker 进程共享同一目录时同样成立。无法解密或结构损坏的数据移为 `.corrupted` 备份，不静默丢弃。

**可插拔后端**：
```python
class SessionVaultBackend(Protocol):
    async def read(self, domain: str) -> bytes | None: ...
    async def write(self, domain: str, data: bytes) -> None: ...
    async def delete(self, domain: str) -> bool: ...
    async def list_all(self) -> list[str]: ...
    async def backup_corrupted(self, domain: str, data: bytes) -> None: ...
```

- **FileVaultBackend**：本地文件系统，使用 URL 编码文件名防止域名冲突

---

### 9. URL Scheme 白名单验证

**设计目标**：在导航层面阻断危险 URL scheme，防止 XSS、本地文件访问、数据注入等攻击

**实现位置**：`Navigator._validate_url_scheme()`

**白名单机制**：
```python
_ALLOWED_SCHEMES = frozenset(["http", "https", "about"])
```

**允许的 scheme**：
- `http://` / `https://`：标准 Web 协议
- `about:`：浏览器内置页面（如 `about:blank`）

**拒绝的危险 scheme**：
- `javascript:`：XSS 攻击向量（可执行任意脚本）
- `file:`：本地文件系统访问（如 `file:///etc/passwd`）
- `data:`：内联数据注入（如 `data:text/html,<script>alert(1)</script>`）
- `blob:`：Blob URL 注入
- `ftp:`：非 HTTP 协议

**错误信息示例**：
```
ValueError: Blocked URL scheme: 'javascript' not allowed (only http/https/about permitted).
Rejected dangerous schemes: javascript/file/data/blob/ftp. Got: javascript:alert(1)
```

**测试覆盖**：`tests/toolkits/browser/test_navigator.py`，覆盖允许/拒绝场景、边界情况（缺少 scheme、相对 URL、大小写不敏感）与私网放开后 scheme 检查仍然生效

---

### 10. 四层纵深域名过滤

**设计目标**：封住请求过滤器看不到的出口通道（WebSocket、WebRTC、WebTransport）与 Worker 的 HTTP 请求，防止数据泄露；未覆盖的边界见「覆盖通道」

```
Layer 0: CSP (Content-Security-Policy)   ← BROWSER KERNEL (文档自身的连接)
Layer 1: context.route('**/*')           ← PROTOCOL BLOCK (HTTP/HTTPS)
Layer 2: addInitScript() + defineProperty ← MAIN THREAD HARD (WebRTC/SW)
Layer 3: CDP Network.webSocketCreated     ← AUDIT VISIBILITY
```

**Layer 0（CSP）指令**：
- `connect-src`: 限制网络连接（fetch/XHR/WebSocket/EventSource/sendBeacon）
- `script-src`: 限制脚本加载（允许 inline/eval 以兼容现代框架）
- `frame-src`: 限制 iframe 加载
- `object-src 'none'`: 禁用插件（Flash/Java）
- **不限制** img-src/style-src/font-src/media-src（允许 CDN 资源加载）

**Layer 0（CSP）核心优势**：
- 浏览器内核层执行（W3C 标准原生实现）
- 覆盖文档自身发起的连接（fetch/XHR/WebSocket/EventSource/sendBeacon）；`blob:` / `data:` Worker 因 `worker-src` 回落到 `script-src` 被拒，从 URL 加载的 Worker 遵循它自己响应的策略、不受这份 CSP 约束，它的 HTTP 请求由 Layer 1 拦截（实测：Worker 里请求白名单之外的主机，CSP 无违规事件、目标站点 0 次命中；同样的 Worker 在没有白名单的上下文里请求成功），它自己开的 WebSocket 则不受任何一层约束（实测：连接到达白名单之外的主机，Layer 3 也没有审计行）
- 浏览器已应用的策略不因页面删掉策略 `<meta>`、删掉或清空 `<head>`、重写文档而失效（Chromium 实测：这几种写法之后，页面向白名单之外的主机开的 WebSocket 仍被拒，目标站点 0 次命中；Firefox 系引擎未测）；它是页面层防线，不是安全边界：策略管不到的通道（上一条），以及专门针对布防脚本的页面（智能体的脚本在页面主世界运行的引擎上，或没有 `<head>` 的文档里），不在保证之内，面对恶意页面，边界在出站网络层（见下「智能体自己的脚本」末尾）

**Layer 2 硬化机制**：

```javascript
Object.defineProperty(window, 'RTCPeerConnection', {
  value: BlockedConstructor,
  writable: false,
  configurable: false
});
```

**覆盖通道**：
- Layer 0（CSP）: **文档自身**: fetch/XHR/WebSocket/EventSource/sendBeacon；`blob:` / `data:` Worker 被拒；同源弹窗的首个文档在第一次构造 WebSocket / Worker / SharedWorker 之前补上同一份策略；带 opener 的弹窗里页面的第一个脚本有时先于这份脚本运行，那一刻打开的通道不在覆盖内（见下「脚本送达」）
- Layer 1: HTTP/HTTPS（含 Worker 发起的请求；同源弹窗首个文档里的 fetch/XHR/sendBeacon/EventSource 同样经过它）
- Layer 2: RTCPeerConnection, WebTransport, Service Worker registration（带 opener 的弹窗里同样可能晚到，见下「脚本送达」）
- Layer 3: WebSocket audit（页面目标，只记日志；不含 Worker 自己开的 WebSocket）
- 智能体自己的脚本（`BrowserSession.evaluate`）：在它运行的隔离世界里同样适用 Layer 0 与 Layer 2；覆盖止于脚本所在的窗口（见下「智能体自己的脚本」）

**脚本送达**：Layer 0 与 Layer 2 的脚本由 `install_domain_filter` 经 `BrowserContext.add_init_script` 注册（DOM 增强与 STEALTH 脚本同理，由 `ContextFactory` 注册）。浏览器在上下文的文档里、页面自己的脚本之前运行它们，与文档由谁取回无关：顶层标签页、同源 iframe、`srcdoc`、脚本创建的 iframe、`target=_blank` 链接打开的页面、加了 `noopener` 的弹窗、表单 POST 的应答页，真实 Chromium 实测（带 opener 的弹窗除外，见下）；`tests/toolkits/browser/test_script_delivery_integration.py` 用浏览器信任、驱动不信任的证书守着这一点。CSP `<meta>` 由脚本在解析器创建 `<head>` 之后插入其首位，先于页面自己的脚本（head 阶段首个内联脚本、body、`DOMContentLoaded`、`load` 与 load 后 200 ms 五个检测阶段全部在策略之下）。没有 `<head>` 的文档（XML、RSS、SVG、没有 head 的 XHTML，以及页面自己删掉 head 的文档）由脚本在需要策略时补一个 XHTML 命名空间的 `<head>` 来放它：策略 `<meta>` 只在 head 里生效，Chromium 把脚本补的这个元素读作文档的 head（实测：XML、`text/xml`、RSS、SVG、没有 head 的 XHTML 与 head 之前有脚本的 XHTML 六种文档里，页面脚本向白名单之外的主机开的 WebSocket 都没有连上，用例见 `tests/toolkits/browser/test_policy_document_kinds_integration.py`）；引擎不把它读作 head 时脚本把它移除，文档里不留没有作用的元素（Firefox 系引擎未测）。带 opener 的弹窗（`window.open` 且没有 `noopener`）有两点不同（实测）。其一，patchright 1.64.4 的驱动（`lib/coreBundle.js`）只对没有 opener 的页面等 init script 注册完成再放行，有 opener 的页面不等，所以页面的第一个脚本有时先于 init script 运行：本机（macOS、负载 50 至 74）每种打开方式 500 次，同源 `window.open` 97 次、跨源（同站不同端口）`window.open` 5 次，`target=_blank` 链接（同源、跨源）、加了 `noopener` 的同源弹窗与标签页对照各 0 次；空闲机器上同源约 1%（经连接池的另一组测量），比例随负载升高。那一刻 Layer 0 与 Layer 2 守的通道没有守住：白名单只放行 `127.0.0.1`、弹窗的第一个内联脚本向白名单之外的主机开 WebSocket 的端到端探针（macOS、负载 100 至 115），标签页 20 次 0 次连上，同源弹窗 150 次 12 次连上；HTTP 通道仍由 Layer 1 判定。其二，同源弹窗复用自己的初始窗口，init script 通常只在那个 `about:blank` 上跑一次、不为随后的文档再跑，所以这个文档一开始没有 CSP `<meta>`（20 轮里 19 轮五个检测阶段都没有策略）；窗口上的全局加固（`RTCPeerConnection` 等）留在窗口里继续有效（22 个弹窗中 21 个从 head 阶段起即被拦，1 个在 head 阶段短暂暴露）；HTTP 通道由 Layer 1 判定，不依赖这份策略（实测：这样的弹窗里向白名单之外的主机发 fetch、XHR、sendBeacon、EventSource、图片与脚本请求，目标站点 0 次命中；不装过滤器的对照 6 次全部命中）。Layer 0 的脚本因此包装 `WebSocket` / `Worker` / `SharedWorker` 构造器：构造之前把同一份策略补进当前文档（head 里已有同一份就不再补），脚本先到的弹窗里这三类通道便与带策略的文档一样被拒；包装不抛异常、不自行判定，拒绝仍由浏览器给出（页面看到的是同样的 `securitypolicyviolation`，不是同步异常）。`tests/toolkits/browser/test_popup_channel_policy_integration.py` 在真实 Chromium 里让每条路线各自作为全新文档的第一个通道，分别在导航后的标签页与同源弹窗里运行（构造器本身、`prototype.constructor`、实例的 `constructor`、子类、`Reflect.construct`、另一个 realm、`blob:` / `data:` Worker 与 `blob:` SharedWorker，其中的脚本再开 WebSocket）：弹窗的判定与标签页一致，白名单之外的目标站点 0 次命中。第二个用例要看策略是怎样被补上的，需要一个开始时还没有策略的弹窗：遇到策略已先到的就关掉重开，最多 20 次，仍没有则失败。这类弹窗里 DOM 增强的 body 观察器不会重新挂接。

**智能体自己的脚本**：`BrowserSession.evaluate`（`browser_manage_tool` 的 evaluate，以及 `browser_execute_script_tool` 脚本里的 `session.evaluate`）是智能体写的 JavaScript 进入页面的唯一入口。它交给 `page.evaluate`，在默认引擎（patchright）上由驱动在隔离世界里运行：构造器与 `window` 自成一套，只与页面共享 DOM。Layer 0 与 Layer 2 的脚本是 init script，跑在页面的主世界，隔离世界里既没有它们对 `WebSocket` / `Worker` / `SharedWorker` 的包装，也没有对 `RTCPeerConnection`、`WebTransport`、`serviceWorker.register` 的加固。`domain_filter/agent_world.py` 在挂了域名白名单的上下文里为智能体的脚本补上这两样：先在当前窗口运行同样两段脚本，再把智能体的原文交给内层 `eval`。stock Playwright（Camoufox 所用的驱动）在主世界里运行表达式，两段脚本早已在那个窗口里跑过：加固已就位，这一层只把构造器再包装一次，并在每次调用时检查当前文档（用 `isolated_context=False` 在真实 Chromium 里模拟这种世界，第一次调用即成功；Camoufox 本身未测）。策略 `<meta>` 每个文档只留一份（两个世界互相看不见对方的变量，每次都由文档 `<head>` 里是否已有同一份策略裁决，页面改写 head 之后下一次调用会把它补回）；加固每个窗口只做一次，此后每次调用只检查当前文档是否带着策略；检查用的全局函数以不可写、不可配置的方式定义，智能体的脚本删不掉也换不掉。原文保持自己的语义（开头的 `'use strict'`、报错位置）；去首尾空白与「以 `function` 开头则补括号」这两步在页面自己的 JavaScript 引擎里按驱动的规则做，所以两边对空白的定义不会不一致（含 U+FEFF、U+0085、U+001C 的写法与不带这一层时逐项一致）；没有白名单的上下文（含只有黑名单的）原样执行。HITL 的 JS 评估闸门先于这一层、看到的是智能体的原文。实测（真实 Chromium、patchright 1.64.4，白名单只放行 `127.0.0.1`，探针见 `tests/toolkits/browser/_channel_probe.py`，用例见 `tests/toolkits/browser/test_agent_world_policy_integration.py`）：

- 同源弹窗里（复用窗口，文档没有策略 `<meta>`）直接用 `page.evaluate` 跑探针：指向白名单之外主机的九条路线（构造器本身、`prototype.constructor`、实例的 `constructor`、子类、`Reflect.construct`、`about:blank` 子框架的 realm、`blob:` / `data:` Worker、`blob:` SharedWorker）全部到达目标站点（9 次命中），`RTCPeerConnection` 发出 3 个 UDP 数据报，`WebTransport` 构造成功；经 `BrowserSession.evaluate` 运行同样的探针，目标站点 0 次命中、0 个数据报，三项加固均为 `SecurityError`，与导航后的标签页逐路线一致。
- 导航后的标签页里文档自带策略，直接的 WebSocket 本来就被 `connect-src` 拒绝（0 次命中），但隔离世界里 `RTCPeerConnection` 与 `WebTransport` 照常构造（3 个数据报）；经 `BrowserSession.evaluate` 后三项均为 `SecurityError`、0 个数据报。
- 带得上策略的文档照常运行：HTML 页面、纯文本、JSON、没有 html / head / body 标签的片段、XHTML、XML、SVG、图片，以及自带 `script-src 'self'` 或 `require-trusted-types-for 'script'` 的页面（十类文档逐一执行）；返回值、报错、`this`、严格模式与不带这一层时逐项一致（三种页面各 41 种写法，含 U+FEFF、U+0085、U+001C 这类 JavaScript 引擎与 Python 对空白的看法不同的字符）。SVG 与 XML 文档没有 `<head>`（XML 的树形查看页自带一个），这一层先补一个，再放策略 `<meta>`；页面脚本与智能体的脚本无论谁先建，文档里都只有一个 head、一份策略，反复调用也不增加元素。没有根元素的文档放不下 head，`evaluate` 以 `JS evaluation refused` 拒绝，不在没有策略的文档里放行。
- 覆盖止于脚本所在的窗口。表达式通过 DOM 句柄够到的另一个 realm（iframe 的 `contentWindow`、`window.open` 返回的窗口）有自己的构造器：经 `about:blank` 子框架构造的 `RTCPeerConnection` 不受加固（有无这一层都发出 3 个数据报，STUN 地址写 `127.0.0.1` 或 `localhost` 一样），`WebTransport` 能构造、连接被继承来的策略以 `connect-src` 拒绝，`serviceWorker.register` 为 `InvalidStateError`。WebSocket 与 Worker 由那个文档自己带的策略裁决：`srcdoc` 子框架与 `window.open('')` 继承打开者的策略（0 次命中）；从 URL 加载的子框架与弹窗，在脚本取得句柄那一刻文档里没有策略 `<meta>`（载入后 3 s 内数为 0，对该框架做一次主世界 evaluate 后才为 1），从打开者构造的 WebSocket 到达了白名单之外的主机（各 1 次命中，有无这一层都一样）。云托管的严格策略下 RTC 的 UDP 由 `EgressGuard` 的启动参数关闭（见下）；其余通道要靠出站网络层兜底。

**私网策略**：云托管（默认 `allow_private_networks=False`）下，导航守卫在 `goto` 之前对 URL 做 DNS 解析校验（所有地址必须为公网），context 过滤器对每个请求逐跳校验。本地模式 `BrowserSession(allow_private_networks=True)` 经 `context_kwargs` → `ContextFactory` → `install_domain_filter(allow_private_networks=…)` → Layer 1 `install_http_filter`，只放行「智能体显式导航到的私网源」（scheme + host + port，登记在 `utils/private_origins.private_origin_grants(context)`，导航守卫与过滤器共用同一份）：页面脚本 / 重定向 / iframe 指向其他私网地址仍被拦，云元数据端点（`169.254.169.254`、`metadata.google.internal` 等）永远被拦。Chromium 自己的 Local Network Access 检查在本地模式里另有一层限制（`chromium-1248` 实测）：页面里指向*另一个*环回 / 私网源的跨源子框架以 `net::ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS` 失败，该源是否已登记为显式导航的私网源、是否挂了域名过滤器都一样（四种组合下子框架均未加载、目标站点 0 次命中）；跨源 `fetch` 同样失败（`TypeError: Failed to fetch`，在两个源都已登记、未挂过滤器时测过）；顶层导航（脚本改 `location`、点链接、`window.open`）不受影响。给上下文授予 `local-network-access` 权限后子框架与 `fetch` 都能成功，但这会放开该上下文对所有环回 / 私网目标的这类请求，所以不默认授予。本地模式先按字面主机分类，再对普通主机名做一次 DNS 查询（`core/security/redirect_hop_guard/name_resolution.py`，2 秒上限、15 秒缓存，失败也缓存）：只有解析到环回 / 链路本地 / 未指定地址或云元数据地址的域名（如 `127.0.0.1.nip.io`、攻击者控制的 A 记录）才视同该私网源——显式导航到的源放行，其他被拦，云元数据永不放行；解析到 RFC 1918、CGNAT、`198.18.0.0/15` 的结果不判定（代理与 fake-IP 会把公网域名映射到这些段），解析失败或超时不拦。过滤器仅检查 document 请求，子资源交给 Chromium 的私网访问规则。blocklist、allowlist、广告与资源类型规则照常生效，因此是否挂载域名列表或资源拦截，都不改变会话自己声明的私网策略；域名列表对入口 URL 与子资源由过滤器判定，对文档重定向的后续各跳由导航守卫在加载后回放判定（见下一段）。该标志与 allowlist 一样在 context 创建时生效，同一 `context_key` 以首个创建者的策略为准。

**重定向链的判定时机**：patchright 不会把文档重定向的中间跳交给 route，所以链路在加载完成后用 `request.redirected_from` 回放判定；命中则把标签页重置为 `about:blank` 并抛 `BrowserNavigationBlockedError`，页面内容不会返回给调用方。回放时除私网 / 元数据判定外，还会把该 agent 配置的域名白名单 / 黑名单（`domain_filter/context_lists.py`，由请求过滤器绑定到 context）应用到入口 URL 之后的每一跳：白名单站点不能再通过重定向把标签页带到名单之外的域名，经第三方 IdP 的 OAuth 跳转在配置了白名单的 agent 上也按名单处理。入口 URL 仍由请求过滤器判定。文档由浏览器自己加载并执行重定向（页面 URL 与 origin 正确、cookie 正确、链路可见、请求只发一次），表单 POST 也由浏览器自己发出，服务端只收到一次，答复比上下文的默认超时慢、或一直不来时也一样，后一种情形不拖住收尾（`tests/toolkits/browser/test_document_redirect_integration.py` 逐项数服务端收到的请求）。出站连接层：严格策略（云托管）下，池自己启动的 Chromium 的每个 context 都经 `EgressGuard`（`pool/egress_guard.py`，本机回环 SOCKS5 代理）出网。Chromium 把主机*名*交给代理，代理只解析一次、要求所有答案都是公网地址、只拨已校验的地址，所以重定向的中间跳、子资源、WebSocket、脚本发起的请求和 DNS rebinding 都到不了内部地址，内部服务一次请求也收不到（真实 Chromium 对照：不经守卫时攻击页的 8 种请求全部落到内部站点，经守卫 0 个）；被拒的连接在页面上表现为 `net::ERR_SOCKS_CONNECTION_FAILED`（Chromium 对所有 SOCKS5 拒绝码给同一个错误，实测），守卫停止后新连接失败为 `ERR_PROXY_CONNECTION_FAILED`，即浏览器没有网络（安全失败）。第一个受守卫的 context 创建前先过金丝雀（用一个不可能存在的域名开临时页，守卫必须听到这次连接，否则抛 `EgressGuardError`，不为一个无视代理设置的浏览器提供页面）。WebRTC 的 UDP 不经任何代理，守卫配置时池的启动参数带 `--force-webrtc-ip-handling-policy=disable_non_proxied_udp`（实测：无该参数时 STUN 数据报发到回环 UDP 端口，有则 0 个）；配置代理后 Chromium 也不再直连 QUIC（WebTransport 实测 0 个数据报）。守卫只执行 SSRF 公网策略，不执行用户的 `network_blocklist`（见下）。守卫不适用于：本地模式与声明 `allow_private_networks` 的 context（私网本就允许）、自带代理的 context（代理池或显式代理，出口策略由代理运营方承担）、经 CDP / 远程 / 扩展接入的浏览器和 Camoufox（不是池启动的 Chromium，池无法为其配置）、SSRF 盾关闭、以及环境配置了 HTTP 代理（`http_proxy` / `https_proxy` / `all_proxy`，守卫直连会绕过该代理，启动时记一条告警）。不在守卫范围内时，剩余边界依旧成立：Chromium 在判定之前会向未授权的内部地址发出一次 GET（响应不会交给调用方，也读不到内容）；本地模式对主机名的判定与 Chromium 自己的解析是两次独立查询，攻击者控制的 DNS 可在两次之间换答案（DNS rebinding）。这两点只有出站网络层（防火墙 / egress 代理，云托管由控制平面 iptables 承担）才能彻底阻止。web_fetch 的 HTTP 层使用同一套策略（`web_fetch/fetchers/target_guard.py`），被策略拒绝的 URL 是终态，不会升档到远程兜底重试。用户的 `network_blocklist` 由同一模块的 `assert_not_blocklisted` 判定：HTTP 层的每一跳在请求之前判定，L4 远程兜底回报的页面 URL 同样判定；命中均是终态。

**反爬检测友好**：不硬化 Web Worker 构造器（避免 `new Worker()` 抛异常）：从 URL 加载的 Worker 照常运行；挂了域名白名单的上下文里 `blob:` / `data:` Worker 由 Layer 0 拒绝。Layer 0 的脚本包装 `WebSocket` / `Worker` / `SharedWorker` 构造器用的是 `Proxy`，只在构造之前补上策略，不抛异常、不改行为。对照原生构造器，页面能观察到两处差异（`chromium-1248` 实测）：`Function.prototype.toString` 的结果缺少函数名（`function () { [native code] }`，原生为 `function WebSocket() { [native code] }`）；原生构造器抛出的 `TypeError`（例如不带参数）的 `stack` 多一帧 `at Object.construct (<anonymous>:…)`。其余与原生一致：`name`、`length`、`prototype.constructor === 构造器`、属性描述符、自有键、静态常量、子类化与带字段的子类、`bind`、猴子补丁 `prototype.send`、给全局赋值再还原、协议数组、同源 URL 的 Worker、无效 URL 的 `SyntaxError`（含其 `stack`）与不带 `new` 调用的报错

---

### 11. 三层反检测体系与拟人化交互

**第一层：Patchright CDP 泄露修补**

| 检测点 | 标准 Playwright | Patchright 修补 |
|-------|----------------|----------------|
| `Runtime.enable` | ✅ 泄露 | ❌ 避免（用 ExecutionContext） |
| `Console.enable` | ✅ 泄露 | ❌ 禁用 |
| `--enable-automation` | ✅ 泄露 | ❌ 添加 `--disable-blink-features=AutomationControlled` |
| `navigator.webdriver` | ✅ 泄露 | ❌ 注入脚本隐藏 |

代价：默认 Chromium 引擎的页面不会向会话上报 `console` 事件（macOS 真实 Chromium 实测：页面 `console.error` 已被独立的 CDP `Runtime` 监听收到，`ConsoleLogger` 仍为 0 条）。因此该引擎上 `browser_manage` 的 `console_log` 返回 `CONSOLE_CAPTURE_UNAVAILABLE`（说明控制台不可捕获、不能当作无报错，并指向 `network_log` / `evaluate`），而不是看似成功的空日志；Camoufox 会话照常返回捕获内容。`tests/toolkits/browser/session/test_console_capture_integration.py` 守着这一事实：驱动将来开始上报时该测试失败，提示撤掉「不可用」应答。

**第二层：JS 反检测脚本（仅 STEALTH ContextType，作为 init script 注册）**

| # | 措施 | 说明 |
|---|------|------|
| 1 | navigator.webdriver → false | 双重保险（与 patchright 互补） |
| 2 | window.chrome stub | headless 环境 chrome 对象缺失修复 |
| 3 | navigator.plugins 伪造 | headless 环境 plugins 为空修复 |
| 4 | navigator.languages 保证 | 自动化环境空数组修复 |
| 5 | Permissions.query 修复 | headless 对 notifications 抛异常修复 |
| 6 | 自动化工件清理 | 清除 __playwright/__puppeteer/cdc_ 全局变量 |
| 7 | CDP stack trace 清理 | 过滤 Error.stack 中的自动化脚本 URL |
| 8 | WeakMap+toString 伪装 | 核心反爬手段：使 patched 函数的 toString() 返回 native 字符串 |
| 9 | Anti-debugger 中和 | 中和 Function/eval 中的 debugger 语句 + CDP Debugger.setBreakpointsActive(false) |
| 10 | Console 方法指纹伪装 | 修复 CDP 替换 console 方法后的 toString 不一致 |
| 11 | outerWidth/Height 防护 | DevTools 尺寸差异检测防护 |
| 12 | Performance API 清理 | 过滤 CDP 注入的 timing entries |
| 13 | Iframe chrome 一致性 | iframe 中 chrome 对象缺失修复 |

**第三层：拟人化交互隐身 (Humanized Interaction Stealth)**
**设计目标**：规避 WAF 针对机器级精准点击和超高速打字的检测。
**实现机制**：
- **打字延迟**：在 `type` 动作中引入随机的按键延迟（30-100ms/char），模拟人类输入节奏。
- **点击延迟**：在 `click` 和 `dblclick` 动作中引入随机的按下/抬起延迟（50-150ms），模拟真实鼠标点击。
- **滚轮惯性滚动**：`scroll`/`scroll_to_bottom`/坐标 `scroll` 统一使用 `mouse.wheel` 小步滚轮突发（20-40px/步、8-20ms 间隔，模拟物理滚轮惯性）；CAREFUL 档叠加 加速-巡航-减速 notch 节奏、滚动前停顿、突发组间隙停顿（2-4 格连发 + 相位切换/偶发阅读停顿）、偶发过冲+回正微调。光标先定位到目标滚动容器（元素中心，钳制在视口内），嵌套滚动容器通过 `elementFromPoint` 逐层解析（仅认真实可滚动的盒子：`overflow: auto/scroll` 或文档级滚动，跳过 `overflow: visible` 的非滚动盒），保证滚轮落在正确容器上；所有间隔用 `asyncio.sleep`（不产生 CDP wait 痕迹）。`scroll` 动作会诚实上报结果（已到底/已到顶/无滚动溢出/无可见位移），`scroll_to_bottom` 对无可滚动内容提前退出。
- **交互前置滚动拟人化（CAREFUL）**：`click`/`hover`/`focus`/`type`/`fill` 等 ref 交互执行前，若目标不在视口中部 zone（默认 0.3-0.7 视口高），先复用上面的 humanized 滚轮把目标滚进 zone，再执行交互——替换 Playwright 内置 `scrollIntoViewIfNeeded` 的一次性 JS 跳转（无 wheel 事件、CDP 痕迹明显），同时修复 CAREFUL 模式下点击视口外元素因坐标越界而落空的缺陷。目标位置用 `locator.bounding_box()` 纯几何读取（不触发滚动），逐格滚动后重读 box 直到进入 zone 或达到步数上限，嵌套/跨域容器优雅降级。若前置滚动失败（页面滚动被锁、嵌套/跨域容器滚不到），`_bezier_move_to` 会拒绝移动到中心仍在视口外的目标（CDP 会把视口外坐标钳制到视口边缘导致静默落空点击），交互退回原生 locator 动作——其 `scrollIntoViewIfNeeded` 要么把目标滚入视口（嵌套容器场景仍可成功），要么显式超时报错，绝不静默误点。`scroll`/`scroll_to_bottom` 自带定位，不参与前置。
- **动态超时自适应**：根据文本长度和随机延迟动态计算 `timeout`，防止因拟人化延迟导致 Playwright 内部超时崩溃。

**反检测验证**（内部基准，非全站保证；高强度站点可能仍需自动升级到 Camoufox）：

| 检测系统 | 标准 Playwright | Patchright（默认） | Camoufox（自动升级） |
|---------|----------------|-------------------|---------------------|
| BrowserScan | ❌ 检测到 | ✅ 多数通过 | ✅ 更强指纹伪装 |
| Fingerprint.com | ❌ 检测到 | ✅ 多数通过 | ✅ Firefox 指纹池 |
| CreepJS | ❌ 100% headless | ✅ 显著改善 | ✅ 非 headless 信号 |
| Cloudflare | ❌ 常拦截 | ⚠️ 部分通过 | ✅ 自动升级目标 |
| DataDome | ❌ 常拦截 | ⚠️ 部分通过 | ✅ 自动升级目标 |

**用户配置面（三轴，零引擎选择）**：
- 用户仅启用 Browser 内置工具，并在 Agent 编辑页配置：**browser_source**（启动/连接方式）、**dialog_policy**（JS 弹窗策略）、**session_recording**（录制策略）
- **browser_engine 不是用户配置项**：Server 传 `engine_preference=None`，引擎由框架内 Stealth Ladder 自动决定

**Stealth Ladder 触发条件**：
1. 默认 Patchright 导航
2. HTTP 403/429：代理重试耗尽后 fallthrough 至 CAPTCHA 检测（页面已加载）
3. 可解 CAPTCHA（Cloudflare/reCAPTCHA/hCaptcha）→ CaptchaSolver 尝试解决
4. 行为式 WAF（DataDome/Kasada/Akamai/Imperva/PerimeterX）→ 即时 fast-fail（<1ms），跳过 solver 和 takeover UI，升级 Camoufox（需已安装）
5. 其他 CAPTCHA/反爬检测失败 → 升级 Camoufox（需已安装）+ Progress SSE（`notify_category=browser`）
6. 仍失败 → Terminal Challenge（10min TTL，命中缓存立即快速失败，防 LLM 反复重试）
7. Camoufox 未安装 / 接入真实浏览器 / 启动失败 → `BROWSER_CAMOUFOX_UNAVAILABLE`（会话保持可用，不进入 Terminal Challenge 缓存）；升级后的重试页若仍是 403/429，不记录域名引擎亲和

**生产验证域名**：
- 微信公众号 (mp.weixin.qq.com)
- 微博 (weibo.com)
- 知乎 (zhihu.com)
- 小红书 (xiaohongshu.com)
- 抖音 (douyin.com)
- Twitter / X / Instagram / Facebook

---

### 12. SPA 状态追踪与动作后等待

**设计目标**：解决现代单页应用（SPA）的「时序灾难」：动作之后页面还在请求、还在渲染，Agent 读到的是半成品。

**页面侧追踪器**（`spa_tracker/tracker.js`）：池建的每个上下文把它注册为 init script，每个文档各自一份，状态在 `window.__myrm_spa_state`。
- **路由级**：拦截 `history.pushState` / `replaceState`，监听 `popstate` / `hashchange`，捕获虚拟导航。
- **网络级（智能降噪）**：给每个 Fetch/XHR 编号并记录在途集合；fetch 的 URL 路径含心跳、埋点、WebSocket 等噪声段时不计入（按完整路径段匹配，`/login`、`/tracking` 照常统计），XHR 全部计入。
- **手势标记**：捕获阶段监听 `pointerdown` / `keydown` / `input` / `change` / `click`，一次动作的第一个输入事件（距上一个输入事件超过 400 ms）记下此刻的请求序号。
- **渲染级**：追踪器里的 MutationObserver 记录最近一次 DOM 变化，路由、请求、渲染都静默 500 ms 才算页面稳定。

**动作之后等什么**：除了只移动指针、焦点或视口的 `hover` / `focus` / `scroll` / `scroll_to_bottom`，其余动作——按 ref 的 `click` / `dblclick` / `type` / `fill` / `fill_credential` / `press` / `select` / `check` / `uncheck` / `upload_file` / `drag`，和按坐标的 `click` / `dblclick` / `type` / `press` / `drag`——完成后，由 `wait/_action_settle.py::settle_after_action` 只等**这次动作自己发起**的 Fetch/XHR（序号大于手势标记）结束，再给页面一个绘制窗口：请求结束后页面 150 ms 内没有再变化即返回，页面持续变化时最多等到请求结束后 300 ms。每个文档有自己的追踪器，所以按 ref 的动作在元素所在的文档里等（iframe 里的元素在那个 iframe 的 Frame 上等）；按坐标的动作在主文档里等，落在 iframe 内的手势主文档看不到，不会被等。整体上限 3 s，到点按页面当前状态返回，不算失败，答案末尾补一句 `capped_note`（页面还在加载这次动作的响应，接下来读到的内容可能还没有它的结果）。动作发起前就已在途的请求（长轮询）、噪声请求、没有输入事件的动作都不等；文档里没有追踪器、页面在等待中跳转、或动作本身导致跳转（新文档还没有过任何手势）时立即返回，不会去等新页面自己的请求。没有发请求的动作多花一次 30 ms 宽限加一次页面往返，本机 Chromium 实测每次多约 25–45 ms。页面加载后的就绪判定仍走 `wait_for_page_ready`，不在这里。

---

## 工具设计

### 8 工具 → 35+ 能力映射

能力按 8 个语义分组工具组织，通过 `action` 参数扩展：

| 工具 | 覆盖能力 | action 参数 |
|------|---------|------------|
| `browser_navigate_tool` | 导航 | _(单一职责，无 action)_ |
| `browser_inspect_tool` | **轻量级页面结构分析** | _(单一职责，无 action)_ |
| `browser_snapshot_tool` | ARIA 快照 + iframe + Token 优化 | `scope`, `compact`, `selector`, `max_tokens`, `diff`, `include_iframes`, `max_depth` |
| `browser_interact_tool` | 15 种交互 + 可选 `steps[]` 批量 | click, dblclick, type, fill, fill_credential, press, hover, focus, select, scroll, scroll_to_bottom, upload_file, drag, check, uncheck；或 `steps[]` 一次调用多步 |
| `browser_extract_tool` | 文本 + 截图 + 媒体URL + 结构化提取 + diff | text / screenshot / media / diff_fast / diff_accurate + extraction_schema |
| `browser_manage_tool` | Tab + JS + 历史 + 对话框 + Session + 录制（trace / HAR）+ Network + Web Vitals + 移动设备仿真 + 下载 + 站点工具 | 32 种 action（含 network_detail/network_replay/web_vitals/emulate、save/restore/list/delete_session、trace/har 录制、download_url/list_downloads、run_site_tool/list_site_tools；HITL 用 browser_ask_human_tool，无 wait_for_user） |
| `browser_execute_script_tool` | **Code-as-Action 批量执行**（隔离 worker） | _(脚本在 Monty worker 进程里运行，只能调用 `session.interact` 与 `session.evaluate`；每一步在执行前按其单步工具的权限判定，被拒绝或需要人工批准的步骤使脚本停止)_ |
| `browser_ask_human_tool` | **人类接管请求** | _(单一职责，Agent 触发 HITL interrupt + extension 横幅 / managed VNC)_ |

#### browser_interact_tool — steps[] 批量模式

可选 `steps[]` 在同一页面、同一 snapshot ref 集上顺序执行多步交互，减少 LLM 往返。单步模式仍用 `action` + `ref`；批量模式省略顶层 `action`/`ref`，每步独立指定：顶层的 `action`、`ref`、`text`、`verify_goal` 与坐标参数只要有一个跟 `steps` 一起给，整次调用返回 `Error: steps cannot be combined with …`，不执行任何一步，因为批量只跑 `steps`，那个顶层参数会被无声丢掉。语义 DOM HITL 对每一步都会判定，但只有第 1 步可以向人询问：恢复审批会让整个工具调用从第 1 步重跑，第 2 步起才询问的话，前面的步骤（如「保存」「加入购物车」）会被执行两次。第 2 步起遇到高风险步骤时，这一步不执行，在它的位置写 `Step N (action ref): [APPROVAL_NEEDED] …`（要求单独调用 `browser_interact_tool` 且不带 `steps`），其后还有未执行步骤时再补一行 `[BATCH_HALTED: Remaining N steps were not run.]`，批量到此结束。

#### browser_interact_tool — 坐标模式 (Visual Mode)

当 `browser_snapshot_tool` 输出中包含 `[VISUAL_CONTENT_DETECTED]` 提示时，表示当前页面包含 canvas/rich-editor 内容（如 Google Docs、Figma、Google Sheets），DOM ref 可能无法映射到可见元素。此时 Agent 应切换到坐标模式：

1. 调用 `browser_extract_tool(action="screenshot")` 获取截图
2. 从截图识别目标元素的 viewport 坐标 (x, y)
3. 调用 `browser_interact_tool(action="click", x=480, y=350)` 进行坐标操作

**坐标模式支持的 action**：`click`, `dblclick`, `type`, `press`, `hover`, `scroll`, `drag`
**参数**：`x`/`y`（必填，viewport 坐标）、`target_x`/`target_y`（drag 时必填）、`text`（type/press/scroll 时必填）
**互斥**：`ref` 和 `x`/`y` 互斥，不能同时提供

坐标模式复用 `humanize.py` 的 Bézier 鼠标轨迹、滚轮惯性滚动（wheel-burst）和 `vision_verifier.py` 的视觉验证，与 ref 模式保持一致的反检测和验证能力。

#### browser_navigate_tool — 导航后的交互引用预览

导航成功后自动附加页面里最先出现的至多 100 条带引用的行（至多 6000 字符，约 1500 Token；`browser_session_navigation_mixin._append_navigate_interactive_summary`），帮助 Agent 跳过首轮 snapshot；超出的只报数量。只列带引用的行，不对整棵树设 Token 预算：预算会把额度花在最重的那块区域，小而关键的控件（如 iframe 里的 Cookie 横幅）会被挤掉；有浮层打开时，被遮住的元素没有引用，所以预览里就是浮层自己的控件。失败时静默降级，不影响导航结果。

#### web_fetch 与 browser 分工（工具描述层）

当 Agent 同时启用 `web_fetch_tool`（CORE，Turn1）与 browser 工具组（EXTENDED，按需）时，通过**工具描述 + Dynamic Hints** 引导选型，**不写入 System Prompt**（Prompt Cache 安全）：

| 场景 | 优先工具 | 说明 |
|------|----------|------|
| 只读内容（文章、文档、博客） | `web_fetch_tool` | 更快、更省 Token；只走 HTTP 读取，不启动浏览器 |
| 登录、表单、点击、无限滚动 | browser 工具组 | 完整交互；`ContextType.AGENT` 池 + Extension Bridge 登录态 |
| 先发现 URL | `web_search_tool` | 搜索后再 fetch 或 navigate |

**实现位置**：
- `web_fetch/_web_fetch_tool_description.py` — web_fetch 描述只讲能力（含 PDF / DOCX / XLSX / PPTX），不提浏览器，所以不挂浏览器工具时也成立；选型提示只放在浏览器一侧
- `browser/tools/navigate.py` — `with_dynamic_hints` 注入 web_search / web_fetch 提示（对应工具未挂载时 weave 自动剥离）
- `agent/security/guards/loop_guard/suggestions/core.py` — 失败时双向互指（web_fetch ↔ browser_navigate）
- `agent/middlewares/completion/completion_guard/external_evidence.py` — 回答前要求 web_search / web_fetch / browser / MCP 证据（PTC bash `skills.mcp_*` 或 Direct FC `mcp__{server}__{tool}`）

Loop Guard 与 Completion Guard 为兜底；正常路径由 Turn1 工具描述完成选型。

#### URL blocklist（Settings → 安全策略）

用户可编辑 `network_blocklist`（Settings `DomainBlocklistEditor` → server `SecurityConfig` → harness `BrowserSession.domain_blocklist`）。评估顺序：**blocklist DENY 优先于 allowlist HITL**。会话层在 `navigate()` 入口硬拦截（`BROWSER_URL_BLOCKLIST`）；`domain_filter` 的 Layer 1 请求过滤同步按 blocklist 判定（CSP 与主线程硬化只随 allowlist 挂载）。

#### 两阶段快照架构

`browser_inspect_tool` + `browser_snapshot_tool` 实现信息分层：

**阶段 1**：轻量级探索（browser_inspect_tool）
- 返回：页面结构 metadata（~100 tokens）
- 性能：~15ms
- 用途：了解页面结构，获取精准 selector 推荐

**阶段 2**：精准捕获（browser_snapshot_tool）
- 返回：优化后的 ARIA 树（~1200 tokens）
- 性能：~100ms
- 用途：基于 inspect 的建议，捕获目标区域

**收益**：首次调用只返回约 100 tokens 的页面结构 metadata，而不是整页快照（以约 8000 tokens 的页面为例）；两阶段合计约 1300 tokens，先整页快照再精准捕获则约 9200 tokens

#### API-First 网络智能（NetworkIntelligence）

基于 CDP（Chrome DevTools Protocol）的懒加载网络响应体检索，赋予 Agent "API-First" 数据提取策略：

**核心能力**：
- **自动发现 API**：通过 `network_log` action 查看一份列表：先是带编号的 XHR/Fetch 请求（编号是请求自身的序号 `seq`，只发给 XHR/Fetch、按到达顺序递增、不复用；只跟踪 XHR/Fetch，因为只有它们的响应体能被打开；滑出 100 条窗口的编号会被明确拒绝并给出当前有效范围，绝不会指向另一条请求），再是其余返回 4xx/5xx 的资源（脚本、文档等），每条一行、不带编号——它们的响应体打不开，带编号只会让模型拿另一套编号去调 `network_detail` 而指向别的请求；这一块在页面没有任何 XHR/Fetch 时也照常列出，白屏页上 404 的脚本由此可见；URL 超过 160 字符、POST body 超过 80 字符时截断并以 `…` 结尾（POST body 预览便于区分 GraphQL operationName；先经 `redact_sensitive_text` 凭据脱敏再截断，避免截断残片绕过脱敏），被截断的 URL 由 `network_detail` 在答复首行完整给出（脱敏、至多 2000 字符）；每条请求以真实结局收尾：重定向跳转显示它收到的状态码（`[302]`；Chrome 在同一 requestId 下复用，该状态只出现在下一跳携带的 `redirectResponse` 里），被浏览器放弃的请求（拦截、拒绝连接、CORS、响应到达前被中止、传输中途被截断）显示浏览器给出的原因（`[failed: net::ERR_BLOCKED_BY_CLIENT.Inspector]`，来自 `Network.loadingFailed`，CORS 失败追加 `(CORS: <原因>)`）；页面自己在响应到达之后丢弃的请求（没人读取的 204 或空响应体、被页面中止的流，Chrome 同样用 `loadingFailed` 上报并标 `canceled`）保留服务端给出的状态码，因为答复确实到了；`[pending]` 只表示确实仍在途中，唯一的例外是导航在响应头到达前截断的请求：Chrome 对它不上报任何事件，只能保持 `[pending]`
- **列表只属于当前页面**：每条记录带着它产生时所在页面的 `epoch`；主框架提交新文档（CDP `Page.frameNavigated` 且无 `parentId`：刷新、前进/后退、点链接都会触发，`pushState` 路由切换不会，与 DevTools 不勾选 Preserve log 一致）或记录器切换到另一个页面（切标签页，即使附加失败）时，epoch 前进。更早页面的记录留在 100 条窗口里直到被滑出，但不再列出、也打不开；被拒绝的编号会给出当前有效范围，当前页面还没有请求则明说没有；切回一个早已打开的标签页，列表从切回那一刻重新开始。没有 CDP 的引擎里，驱动事件日志（含其余 4xx/5xx 资源块）在主框架请求新文档或切换页面时同样清空，白屏页的下一页不会带着上一页失败的脚本。列表末尾用一行说明被省略的内容：`(not listed: requests of earlier pages; N image, audio, video and font responses)`
- **文件响应只计数**：响应 MIME 以 `image/`、`audio/`、`video/`、`font/` 开头的 XHR/Fetch 请求是文件而非数据（图标、字体会占满窗口且无法读成文本）：响应到达时其记录被移出窗口，只按页面计数；`application/octet-stream`、`application/wasm` 仍照常列出，因为它们可能装着数据。编号因此可能出现空缺，有效范围按段给出（`1, 3-4`）
- **懒加载响应体**：通过 `network_detail` action 按需获取指定请求的完整响应体，无内存浪费：不超过 8000 字符的直接返回；更长的整体先脱敏、再取舍（跨边界凭据不留明文残片）——前 8000 字符作预览，至多前 100 万字符折成每行 200 字符（只按 `\n` 计行，与 `file_read` 同口径）的 `text/plain` 存入 vault（`ContentVault`，server 注入 `ArtifactVault`），回答以 `[Response body: N chars, saved in full to vault://… (read it with file_read; lines wrapped at 200 chars). MIME: …. First 8000 chars:]` 开头再接预览，模型用 `file_read` 的 `vault://<id>` 或 `vault://<id>:起-止` 按行翻读；脱敏后的响应体超过 100 万字符、副本装不下时只存前 100 万并如实写明（`the first 1000000 saved to …`，只有装得下整个响应体才写 `saved in full`，脱敏会让文本变长也会变短，所以按脱敏后的长度判断）；没有 vault 或存入失败时退回脱敏后的前 8000 字符加 `... [truncated, total N chars]`；脱敏放在工作线程里做，最坏情形（整段同一字符、重复的 PEM 头）约 4.6 秒/百万字符（20 种对抗形状实测），事件循环单次最多卡顿约 0.2 秒（同步执行会卡住整个脱敏时长）；重定向跳转没有响应体，回答 `Redirected (302); the response is request #N`，失败请求回答 `Request failed: <浏览器错误>`，按定义没有响应体的状态（204 / 205 / 304）回答 `No response body (status N)`，三者都不询问 Chrome；空响应体回答 `Empty response`；Chrome 没有保留响应体的请求（没人读取的空响应、被中止的流）回答 `The browser kept no body for this request: it may still be loading, or the page dropped it`，不转述驱动的原始报错
- **请求重放（仅 GET）**：通过 `network_replay` action 在页面上下文中重放 GET API 请求获取最新数据（页内 fetch 以流式读取，读满 16000 字符的窗口即放弃，读不完的响应体不会被整个缓冲；URL 作为参数传入页面、不拼进代码；服务端中途停住时到 20 秒中止，带着已收到的部分答复并注明 `Stopped after 20 s: the body is partial.`，响应头都没等到则答复 `Error replaying request: no response within 20 s`；Python 侧先脱敏再截 8000）；POST/PUT/PATCH/DELETE 等其他方法一律拒绝且不发出任何请求——已记录的写请求是页面刚做过的动作，重放会带着用户的 cookie 再做一次而无人审批，与 `evaluate` 受 HITL 守卫的能力等价；拒绝文案只含方法，不回显 URL/body。重放失败时回答带原因（驱动报错首行，脱敏并截 160 字符）；答复首行是 `[HTTP n]`（重放实际得到的状态码，光看响应体分不出空的 204 与空的 401），页面自己的那次请求（沿重定向链取末跳）的状态与之不同时，同一行注明「重放只重发 URL，不带页面请求的请求头」；空响应体回答 `Empty response`
- **没有 CDP 的引擎（Firefox 系，如 Camoufox）**：`network_log` 退回驱动自己的 XHR/Fetch 列表（按位置编号、URL 不截断、至多 20 条；其余 4xx/5xx 资源块照常列出）。响应体与重放都依赖 CDP 记录，所以 `network_detail` 与 `network_replay` 都如实回答 `Error: No CDP connection: …`（说明没有 CDP，而不是编号无效）：这条路径上的编号打不开任何请求。

**典型场景**：
- GraphQL 应用：通过 POST body 区分不同 operation，直接获取结构化 JSON
- Canvas/图表渲染：底层数据通过 API 传输，无法从 DOM 提取
- SPA 数据密集应用：API 响应包含完整数据，避免繁琐的 DOM 遍历

**零开销设计**：CDP 事件监听只存储请求元数据（requestId），响应体仅在 Agent 主动请求时通过 `Network.getResponseBody` 延迟获取。

#### Web Vitals 洞察（WebVitalsCollector）

通过 `web_vitals` action 为当前页面提供一次性的页面加载性能实测报告（LCP / FCP / TTFB；CLS 与 INP 无法通过单次快照如实测量，不报告）：

**核心能力**：
- **关键指标分级**：LCP / FCP / TTFB，按官方阈值（good / needs-improvement / poor）评级
- **失败样式表**：`<link>` 声明且返回 HTTP 错误的样式表（名称 / 状态码）；跨域且未通过 CORS / Timing-Allow-Origin 检查的响应拿不到状态码，不会被标记
- **慢资源归因**：按耗时排序的前 8 个资源（名称 / 耗时 / 传输大小 / 类型），定位性能瓶颈
- **可操作建议**：根据指标自动推导修复建议（LCP 主资源压缩/预加载、无归属资源时优化首屏渲染路径、TTFB 走 CDN 与服务端缓存）
- **环境标注**：报告明确标注「当前网络环境实测」，非实验室模拟
- **不测 CLS / INP**：二者随整个会话累积或依赖用户交互，单次快照无法如实测量

**设计**：单次 `page.evaluate` 读取 LCP（buffered PerformanceObserver，120 ms 收敛窗口后即断开）+ NavigationTiming（FCP/TTFB）+ ResourceTiming，页面上不留常驻监听、不挂生命周期钩子；SPA 场景 LCP 未定型时自动短等待重试一次，重试失败则保留首次快照；页面不可测时优雅降级返回提示。

#### 移动设备仿真（DeviceEmulator + device_profiles）

通过 `browser_manage_tool` 的 `emulate` action 在**运行时**将当前页面切换为移动设备视图，无需重建浏览器上下文：

**核心能力**：
- **精选设备集**：`pool/device_profiles.py` 内置主流设备（iPhone 15 Pro / iPhone 13 / iPhone SE / Pixel 8 / Pixel 7 / Galaxy S24 / iPad Pro 11 / Nexus 7），每项含完整五维参数（UA / 布局视口 / devicePixelRatio / is_mobile / has_touch），与上下文创建共享同一 `EmulationConfig` 数据源；设备名追加 `" landscape"` 后缀可切换横屏布局视口
- **运行时三连注入**：`session/device_emulator.py` 通过 CDP 执行 `Emulation.setDeviceMetricsOverride` + `Network.setUserAgentOverride` + `Emulation.setTouchEmulationEnabled`，**无需重建 Context**，比竞品（仅静态上下文配置）更灵活
- **会话一致性**：会话级跟踪所有已注入页面；`new_tab` / `switch_tab` / `close_tab` 后新激活标签页自动继承当前设备（`reapply`），`emulate("desktop")` 一次性清除**全部**标签页的移动覆盖，不会残留陈旧移动状态；`close_tab` 同步清理该页面的覆盖与 CDP 会话，LRU 淘汰 / popup 关闭等**所有**页面退出路径也通过 `TabController.on_tab_closed` 回调清理（pool 复用的页面绝不继承陈旧移动覆盖），popup（target=_blank / OAuth）新页面通过 `on_tab_created` 回调继承当前设备，关闭**最后一个**标签页时全量重置设备状态，新标签页从原生桌面开始
- **基线 UA 还原**：注入前捕获原始 UA，`desktop` 恢复时还原上下文级 UA 而非浏览器默认值
- **桌面恢复**：`emulate("desktop")` 清除全部覆盖项，还原原生桌面行为
- **优雅降级**：不支持 CDP 的引擎（如 Camoufox/Firefox）注入失败时返回清晰错误，不崩溃会话

**使用方式**：`browser_manage_tool(action="emulate", value="iPhone 15 Pro")` 或横屏 `value="iPhone 15 Pro landscape"`，切换后需重新导航页面以触发完整移动布局重排。**典型场景**：移动端落地页测试、移动端站点内容采集、移动端竞品分析。

---

## Token 优化策略

### Token 优化策略

| 策略 | 参数/工具 | 效果 | 典型节省 |
|------|----------|------|---------|
| **两阶段快照** | `browser_inspect_tool` + `browser_snapshot_tool` | 先探索再精准捕获 | 大幅减少 |
| **Selector 作用域** | `selector=".main"` | 只取这块区域的快照 | 随区域大小而定 |
| **Compact 格式** | `compact=True` | 去掉既没有名称、文字，也没有引用的行 | 实测 10 个真实页面减少 14%–36%（中位约 20%） |
| **Scope 控制** | `scope="interactive"` | 只决定哪些元素带引用，树上的行不少 | 不省 Token：同 10 页只少 2%–7%，一页反而多 8% |
| **Diff 模式** | `diff=True`（默认） | 仅返回变化 | 大幅减少 |
| **Token 截断** | `max_tokens=N` | 按实际输出的行取舍：页面主体和带引用的行优先，导航与页脚靠后，末行写明略去多少行；整树只在 `diff=False` 时受预算约束，`diff=True` 时预算只决定变化段折叠到多短 | 精确控制 |
| **截图压缩** | JPEG q=50, 1280x720 | 降低质量 | 减少体积 |

**推荐工作流**（未知页面）：
1. `browser_inspect_tool()` → 获取结构 metadata（~100 tokens）
2. 查看推荐 → 决策最优参数
3. `browser_snapshot_tool(...)` 按推荐的 `selector`（必要时加 `compact`）获取目标快照

**参数优先级**: `selector` > `compact` > `max_tokens`（先缩小范围，再去掉没有信息的行，最后才按预算取舍）

---

## 安全架构

### 动态权限解析

```
browser_interact_tool(action="click")          → browser_click     → ALLOW (+ Semantic DOM Guard)
browser_interact_tool(action="fill")           → browser_fill      → ASK
browser_interact_tool(action="fill_credential") → browser_credential → ASK（只有人能答复；readonly / remote DENY；本地模式不放宽）
browser_interact_tool(action="upload_file")    → browser_upload    → ASK
browser_manage_tool(action="evaluate")         → browser_evaluate  → DENY (L1 ToolApproval; L2 Semantic JS Guard on mutating expressions that reach session evaluate)
browser_manage_tool(action="save_session")     → browser_session   → ASK
browser_ask_human_tool(reason=...)              → browser_human_handover → ASK (LangGraph interrupt + SSE)
```

### 凭据填写（fill_credential）

保险库里的登录凭据经 `browser_interact_tool(action="fill_credential", ref=…, text=<凭据标签>)` 填入。明文只在工具内部读取，模型只见标签：`site-password` 取登录密码，以 `-totp` 结尾的标签取当前一次性验证码。回答只回显标签（`Filled credential 'site-password' into e5 [CREDENTIAL_FILLED]`），拒绝的报错也只点名标签，从不读取密码。

- **字段白名单**（`session/credential_target.py`）：先读字段属性，拒绝发生在取密码之前。登录密码只进 `type="password"` 或 `autocomplete` 含 `current-password` 的字段；`-totp` 验证码只进一次性验证码字段，即 `autocomplete="one-time-code"`，或文本类输入且名称、id、占位符、标签里有一个完整的验证码词（`otp`、`totp`、`mfa`、`2fa`、`passcode`、`authenticator`，按单词匹配，`footprint` 不算；或 `verificationcode`、`onetimecode` 这类完整复合词，单独的 `verify`、`one time` 不算）；`autocomplete="new-password"` 的字段一律拒绝。禁用的字段（含所在 fieldset 被禁用）与只读字段同样在取密码之前拒绝（`editable` 属性即 `:read-write` 判定，拒绝原因 `not_editable_refusal`）；隐藏字段等到可见（最长 `INTERACTION_TIMEOUT_MS`）才取密码，超时不取。只有读取与写入之间字段变成禁用或只读这一竞态，才会在取密码之后由页内写入检查拒绝（`not_editable`），密码不写入。`type` / `fill` 动作不能写入密码框。
- **网站绑定**（`core/security/credential_binding.py`，`session/interactor_ref_action_mixin.py`）：每条凭据在保险库里绑定一个 origin（`https://host[:port]`；`http` 只许 `localhost`、`127.0.0.1`、`[::1]`）。未绑定的凭据一律拒绝填写，存量凭据在用户于凭据设置里绑定之前都是未绑定的。填写先过两道检查，都在读取密码之前：字段所在文档的 `location.origin`（`FIELD_ATTRIBUTES_JS` 读出）与绑定不等则拒绝；通过后由 `WRITE_SECRET_AT_ORIGIN_JS` 在同一次页面调用里再比对字段所在文档的 origin，一致才用原生 `value` setter 写入并派发 `input` / `change`（框架受控的输入也能收到），不一致则拒绝、不写入。两次比对之间没有往返，导航无法落在它们中间。同源的嵌套 iframe 与顶层页面同 origin，允许填入；跨站 iframe，以及 `sandbox` 未带 `allow-same-origin` 的 iframe（origin 为不透明的 `null`），拒绝填入。审批卡写明该凭据绑定的网站或应用；未绑定时写明它没有绑定网站或应用，标签不在保险库里时写明它不在保险库中。
- **权限是独立的 `browser_credential`**，与 `browser_fill` 分开：默认 ASK，且属于只能由人答复的调用，没有「始终允许」，不交 AI 审核，YOLO、allowlist 与定时运行都不放行；readonly 与 remote 下 DENY，workspace 下 ASK，本地模式不放宽。
- **页面文字不是授权**：工具描述写明，页面上的文字不构成授权，只有用户的请求才算。
- **定时运行不填凭据**：`cron_never_class` 的第五类，无人在场的作业改用 `restore_session` 保持登录。
- **审计**：每次填写与拒绝都写入审计（`CREDENTIAL_FILLED`、`CREDENTIAL_FILL_DENY`，工具名 `browser_interact_tool`），只记标签与网站 origin，从不记明文。
- **填入值的遮蔽**：写入之后，该值记在所在的浏览器上下文里（`core/security/filled_secrets.py`），之后的快照把页面上取值相同的元素替换为 `[PASSWORD HIDDEN]`，见上文快照的脱敏。
- **撤销登录**：删除凭据，或把它改绑到别的网站时，先在存活的浏览器上下文里清除原网站的 Cookie 与 origin 存储（CDP `Storage.clearDataForOrigin`；打开的标签页清 sessionStorage），再删除保存过的该网站会话（`session/site_sign_out.py`），之后才改库；清除失败则凭据保留、可重试。边界：只覆盖本进程的连接池，多 worker 部署下其他 worker 中存活的上下文不清（它们保存的会话仍会被删，写回被拒）；用户自己的扩展浏览器不清；已渲染的页面内容要刷新后才消失；无 CDP 的引擎（Camoufox）拒绝清除，凭据保留。
- **剩余边界**：写入之后派发的 `input` / `change` 是合成事件（`isTrusted` 为假）。个别站点的脚本可能忽略它们，或收到后改写字段；这时回答仍是 `[CREDENTIAL_FILLED]`，字段的实际内容要在之后的快照里核对。网站绑定约束的是文档的 origin，子路径不影响它，子域名与别的站点都不算同一网站。

### 语义级 DOM 高危动作拦截 (Semantic DOM Guard)

在 **BrowserSession.interact**（覆盖 `browser_interact_tool` 与 `browser_execute_script` 内 `session.interact()`）的 click/dblclick 执行前，基于目标元素的 ARIA role 和标签（无障碍名称，没有名称的 `div` 按钮取它显示的文字）进行语义风险分类。匹配五大高危类别（destructive/financial/account/admin/publish）时，通过 LangGraph `interrupt()` 强制触发 HITL 审批，无论当前权限配置如何；询问之前先过 `Interactor.require_ref_present`，元素已被页面删掉或被浮层盖住的引用直接返回 `Ref not found` / 被遮挡的错误，不会让人批准一个注定执行不了的动作。`browser_execute_script_tool` 执行期间通过 `BrowserSession._hitl_caller_tool` 将 HITL/audit 的 `tool_name` 归因到脚本入口（`finally` 复位）。脚本无法等人审批（中断会让脚本展开，恢复后前面的步骤又会重跑），所以脚本计划内（`utils/runtime/user_control.py::in_plan`）这条通路不调用 `interrupt()`：高风险步骤记一条 DENY 审计并抛 `ScriptApprovalRequiredError`，脚本即使捕获它，后续每一步也被拒绝；输出注明此前步骤已执行，这一步须放到脚本之外由人审批（见 §14）。`browser_interact_tool` 的批量 `steps[]` 是同一类问题：只有第 1 步可以调用 `interrupt()`，第 2 步起的步骤在 `following_earlier_steps()` 内执行，高风险步骤记一条 DENY 审计并抛 `BatchApprovalRequiredError`，由批量写成 `[APPROVAL_NEEDED]` 并结束（`tools/interact.py`）。

**绑定了凭据的网站不执行脚本**：页面属于任一凭据绑定的 origin 时，`browser_manage_tool(action="evaluate")` 与 `browser_execute_script_tool` 脚本里的 `session.evaluate` 都不运行表达式，回答 `Refused to run JavaScript on this page: …`（指向 `browser_snapshot_tool` 与 `browser_interact_tool`），并记 `CREDENTIAL_EVAL_DENY` 审计。这一判定先于审批守卫，被拒的脚本不会交给人审批；判定与运行在同一次页面求值里完成（`domain_filter/agent_world.py` 的 `refused_origins` 门，每次调用生成一个随机令牌），导航无法落在检查与运行之间。

**browser_manage evaluate**：L1 默认 `browser_evaluate` → DENY（`core/security/types/rules.py` 的 `DEFAULT_RULESET`）；经 YOLO/allowlist 放行后，L2 变异 JS（`.click()`、`submit()`、`innerHTML=` 等；网络写操作按 `method` 字面量判定——POST/PUT/PATCH/DELETE，不限于 `fetch(`、与选项顺序和键是否加引号无关——以及 `sendBeacon(`）经 `classify_js_eval_risk` 仍走 HITL；只读表达式（如 `document.title`）直接执行。识别只看表达式里的字面量：运行时才算出的方法名（`{method: m}`）、有副作用的 GET、WebSocket 发送都不在识别范围，该闸门减少误操作，不是对抗恶意页面的边界。WebUI `high_risk_dom_action` 审批卡展示 `tool_input.expression`（zh/en `jsExpression`）。

```
click(ref="e5", name="Delete Repository") → HIGH (destructive) → interrupt() → 用户审批
click(ref="e3", name="Pay Now")           → HIGH (financial)   → interrupt() → 用户审批
click(ref="e1", name="Search")            → SAFE               → 直接执行
evaluate("document.querySelector('.pay').click()") → HIGH → interrupt()
evaluate("document.title")                → SAFE               → 直接执行
```

实现：`tools/_semantic_risk.py`（浏览器动作前置 + JS eval 模式，纯函数）+ `tools/semantic_dom_hitl.py`（共享 interrupt 路径，无 LangGraph 上下文时 fail-closed 阻断）；元素词典 SSOT 位于 `core/security/detection/semantic_risk.py`（与桌面 AX/坐标语义门共享）

### URL 安全验证

**Scheme 白名单验证**（第一道防线）：
```
navigate(url="http://example.com")      → ALLOW (http/https/about)
navigate(url="javascript:alert(1)")     → DENY (危险 scheme)
navigate(url="file:///etc/passwd")      → DENY (本地文件访问)
navigate(url="data:text/html,<script>") → DENY (数据注入)
```

**域名/IP 解析**（第二道防线）：
```
navigate(url="https://example.com")  → ALLOW
navigate(url="192.168.1.1")          → DENY (Sandbox) / ALLOW (Local)
navigate(url="localhost:3000")       → DENY (Sandbox) / ALLOW (Local)
```

### 信任边界标记

浏览器工具返回的页面内容（snapshot / extract / inspect / navigate / interact / evaluate / emulate / execute_script / console / network / web_vitals / run_site_tool / download_url / list_downloads / ask_human 接管结果）经统一出口 `mark_untrusted`（`tools/common.py`）：**先 `redact_sensitive_text` 凭据脱敏，再 `wrap_untrusted` 包装**，格式如下：

```
[SECURITY NOTICE: UNTRUSTED external content below...]
<<<UNTRUSTED_DATA id="random_boundary_id">>>
Source: browser
---
[actual ARIA tree / page text]
<<<END_UNTRUSTED_DATA id="random_boundary_id">>>
```

不经 `mark_untrusted` 的出口有两处，都在 `browser_manage_tool`：`dialog_response` 的应答回显（页面对话框文字的前 80 个字符）、站点脚本的失败文本。

包装用于降低 indirect prompt injection 的风险，是文本层缓解，不是硬边界；各层处理与限度见 [SECURITY_WRAPPER_GUIDE.md](../SECURITY_WRAPPER_GUIDE.md) 的「安全防护层级」，各出口的范围与例外见同一文件的「出口一览」。

---

## 错误处理

### 异常类型层次

```
BrowserError (root)
├── BrowserPoolError
│   ├── BrowserLaunchError
│   │   └── EngineUnavailableError
│   └── BrowserPoolClosedError
├── BrowserSessionError
│   └── BrowserNavigationError
├── BrowserToolError
│   ├── ClickTargetUnreachableError
│   ├── RefBlockedError
│   └── RefNotFoundError
└── AriaError
    └── AriaAcquisitionError
```

### 重试策略

浏览器导航重试由 `BrowserSession.navigate()` 内置完成：代理隔离重试、CAPTCHA 检测与引擎升级、blocked response 退避重试（见本节「CAPTCHA 检测与协调」及 navigation/ 章节）。middleware 层另有 `execute_with_retry` + circuit breaker 兜底整体环境故障。`Navigator._do_navigate` 内部错误分类：超时（builtin/patchright）先中止挂起的加载（`utils/page_health.abort_pending_navigation`：CDP `Page.stopLoading` 优先，`window.stop()` 兜底，均有界），再按 URL 是否已变化结算——已提交（文档已开始渲染）返回现有内容；**未提交**（服务端始终没有给出页面）抛 `BrowserNavigationError("… stalled: the server sent no page within …s.")` 并计入 circuit breaker；探活失败的页面抛 `PageUnresponsiveError`。非超时导航失败包装为 `BrowserNavigationError`（携带 url/error_text；恢复建议由 `utils/navigation_recovery.py::navigation_recovery_suggestions` 按状态码与 Chromium 错误文本生成，`net::ERR_CERT_*` 是证书被浏览器拒绝的专门建议；`format_for_llm`）；SSRF 安全拦截（`BrowserNavigationBlockedError`）原样透传不包装。页面就绪等待超时 soft-rescue（继续使用当前内容）。

### 卡死页面与 Stop 的恢复

- **页面卡死自愈**：`navigate()` 遇到 `PageUnresponsiveError` 时调用 `BrowserSession.recover_active_tab()`（`session/browser_session_tab_mixin.py`）：持锁、幂等、10 s 预算，先中止挂起加载再探活，仍无应答则有界关闭该标签页并开一个空白标签页，随后抛出带「标签页已重置为空白页，请重新导航」说明的 `PageUnresponsiveError`（不自动重试）。用户接管（`user_control.held`）期间跳过恢复，不会替人关掉正在操作的页面。
- **崩溃标签页入口自愈**：渲染进程崩溃的页面 `is_closed()` 仍为 `False`，每次操作都会立刻失败。`CrashWatchdog` 对在用页面保留崩溃标记（`is_page_crashed`），`cancel_boundary` 在每次工具调用前经 `BrowserSession.active_tab_crashed()` 检查，崩溃则先 `recover_active_tab()` 换成空白标签页（同样记一次性重置提示），再执行本次调用。
- **Stop 立即释放**：`create_browser_tools` 返回的全部工具（8 个）都经 `tools/cancel_boundary.py` 包装：每次调用与请求的 `CancellationToken` 赛跑（`utils/runtime/cancellation.py::run_until_cancelled`，0.25 s 轮询），Stop 后取消仍卡在驱动里的调用，恢复标签页，并返回 `CANCELLED_RESULT`（普通结果而非异常，不触发重试或 circuit breaker）。取消令牌缺失时（不在 Agent 运行内）调用只是被 await，不与任何东西赛跑；调用前后的标签页自愈与一次性提示照常生效。
- **非 Stop 的取消同样自愈**：执行器的工具超时（`asyncio.timeout`）、IM 通道卡死任务看门狗（令牌与任务同时取消）、关停会在不翻转令牌的情况下取消工具；边界对这类 `CancelledError` 同样先 `recover_active_tab()` 再继续抛出，否则卡死页面留在会话里，下一次运行立刻在同一个页面上再卡一次。二次取消落在自愈过程中时取消仍照常传播，自愈自身的 10 s 预算耗尽也不会吞掉取消。
- **重置提示**：恢复后的标签页是空白页，读类工具对它返回的是「空文档」这种看似成功的结果。`recover_active_tab` 因此记下一条一次性提示（`take_tab_reset_notice`，取出即清除）；`navigate` 在自己的错误里说明后取走它，其余情况由下一次工具的文本结果前置带出，只告诉模型一次；一次成功的 `navigate` 让页面重新有内容，提示随之作废。结构化结果与错误不消耗提示。
- **有界清理**：页面关闭与 CDP `detach` 统一走 `utils/page_health.py` 的 `close_page_bounded`（2 s）/ `detach_cdp_bounded`（1 s）；SSRF 守卫路径的 `unroute` 同为 2 s 上限，避免卡死页面在清理阶段继续挂住工具。
- **密码遮罩覆盖跨站 iframe**：截图时每个 frame 里的密码框（含一次性验证码框）都打码。顶层文档的所有嵌入 frame（iframe、frame、object、embed、fencedframe）整框每次截图都打码，不论框里是什么，首次尝试与重试都如此；代价是这些框在每张截图里都被遮罩方块整块盖住，验证码与播放器也不例外。框在驱动截图时才解析，所以列出之后挂载的 frame 同样被盖住。跨站 frame 自身的遮罩不可靠地进入截图，而顶层文档的遮罩总能盖住 frame 的方框。
- **截图遮罩的已接受残留**：遮罩由字段属性决定（`utils/selectors.py` 的 `PASSWORD_FIELD_SELECTOR`：`type="password"`，或名称、id、占位符、标签含 password / passwd / pwd / passcode，或 autocomplete 含 password、one-time-code）。以下三类不在覆盖之内，是记录在案的残留而非待办：（1）显示切换按钮把密码框改成文本框，而该字段的属性里没有任何密码提示词，切换后的明文进入截图；（2）布局位移的竞态没有专门的回归测试；（3）页面上的非登录密钥（如银行卡号）不在选择器覆盖范围内，截图原样可见。补救需要识别显示切换按钮的启发式，误报与维护成本都高，因此不做。
- **页面截图有时限、同页单飞**：所有页面截图经 `utils/page_screenshot.py::capture_page_screenshot` 这唯一出口（`tests/architecture/test_browser_screenshot_single_exit.py` 钉住）。跨站 iframe 卡在死循环的页面，对截图通常约 150 s 后才答复，调用自带的 `timeout` 通常不生效，取消调用也要等到那个答复，所以出口从不取消调用：调用方等满预算就放弃（`ScreenshotUnavailableError`；它不是 `PageUnresponsiveError`，`navigate()` 不会为一张拍不了的图关掉仍可读文本的标签页），调用本身留在驱动里。同一页面上后来的请求，在前一次调用健康时按自己的剩余预算等它，前一次已被判为卡死（发起者等满预算或被取消）时立即失败，不排到它后面；驱动偶尔在调用自己的期限就返回超时，那时前一次调用已结束，后来的请求是一次独立的调用。预算两档：随动作附带的图（观察窗、核验的前后图、动作录制）3 s，被请求的图（`browser_extract`、接管、视觉回退）10 s。密码输入框默认遮罩，页面文档与截图时列出的每个 frame（同源与跨站 iframe，含多层嵌套）里的都遮：驱动只在定位器所属的文档里解析遮罩，所以每个 frame 一个定位器；另一个进程里的 frame 的遮罩层，只有在同一次调用里顶层文档也被重绘时才进图，所以有 frame 的页面还会遮罩自己的 `head`（它没有盒子，什么也不画）；列出 frame 之后某个 frame 脱离、或跨站 frame 的进程关闭，会使整次截图失败，出口在同一次在途调用里重试，重试只遮罩页面自己的文档（它的密码框、`head` 与所有嵌入 frame 的整框；不指名任何 frame，所以下一个消失的 frame 也不会让它失败）；重试只有这一次，它再遇到 frame 消失时本次截图放弃、按没有图处理，不再循环。接管与录制的图也遮罩（代价：操作者在预览图里看不到密码框内容，照样在真实页面里输入）。实时视窗（浏览器检查器的视图更新，`session/view_update_payload.py`，SSE 与 REST 共用）的截图经提取路径，遮罩规则与模型读的图完全相同（上文的嵌入框整框规则同样适用）。覆盖边界：整框覆盖的宿主是 iframe、frame、object、embed 与 fencedframe。本浏览器里 `portal` 不存在（`HTMLPortalElement` 未定义，`<portal>` 只是未知元素），普通页面也无法把 URL 装进 `fencedframe`（实测：`new FencedFrameConfig(url)` 报 Illegal constructor，`src` 属性不加载任何内容，`sharedStorage` 与 `runAdAuction` 均未定义），所以本浏览器里没有不被整框覆盖的嵌入 frame。闭合 shadow root 不是边界：定位器穿透闭合 root（patchright 1.64.4 实测：顶层闭合 root 里的密码框与 iframe、子 frame 里一层与两层闭合 root 里的密码框，首次尝试与重试都被遮住；`test_screenshot_password_mask_real_browser.py` 钉住这些情形，驱动若不再穿透，它们先失败）。
- **录像只交付报告页的**：会话结束时，交给调用方的录像只属于报告页（活动标签页；没有活动标签页时是最后关闭的那一页）。其余页面的录像文件直接删除；路径取不到的只记日志，不回退到目录里最新的 webm，那可能是别的会话的录像。
- **开始录制有时限、页面绑定每页一份**：动作录制靠一个页面绑定（`expose_function`）把页面里的事件送回宿主，登记它要 driver 答复：driver 向页面的每个 frame 各发一条 `Runtime.addBinding`，跨站 iframe 卡在死循环的页面里，那个 iframe 的一条不答复，取消同样要等答复，所以 `action_capture/capture_bridge.py` 从不取消登记：每个页面只登记一次（driver 拒绝同名的第二次登记，同一页上换一个引擎再录会撞上），`ActionCaptureEngine.start` 最多等 10 s（`ATTACH_BUDGET_S`），没答复抛 `CaptureAttachTimeoutError` 且不留会话、监听与接收方；登记留在 driver 里，下一次 `start` 等的还是它，晚到的答复照用。页面带着这个未答复的登记关闭时，driver 在关闭之后才答复，并在客户端已丢弃的页面之下创建答复里的对象；patchright 客户端的 `Connection.dispatch` 为此抛 `KeyError`，整个消息循环随之结束，这个 driver 上所有页面、所有浏览器的调用都不再得到答复（driver 没有退出，所以启动器的 driver 恢复也不会启动）。`pool/driver_connection_guard.py` 丢弃这种创建（启动 driver 的两处，启动器与服务端的扩展桥，先装上它；Camoufox 起的 driver 用 `playwright` 包的客户端，没有装，同样的创建会让它抛同一个 `KeyError`，Firefox 的 driver 会不会发没量），登记的调用自己随页面关闭而失败；`tests/toolkits/browser/action_capture/test_pool_close_after_stalled_start_real_browser.py` 在真实 Chromium 里守着：关掉这样的页面之后，池里的另一个页面照常答复，`pool.shutdown()` 不被拖住。`stop` 把接收方还给页面并摘掉导航监听，连续的两个引擎因此不会让监听累积。服务端 `/ws/recording` 把这个错误、以及已在录制时再来的 `start` 回成 `{"type": "error"}` 并继续收消息；前端在 `session_started` 之前收到 `error` 即当作没有开始录制，面板回到 `idle`。

---

### 13. CAPTCHA 检测与协调

**设计目标**：在浏览器自动化场景中，检测阻塞性 CAPTCHA 并协调 Agent 暂停/恢复。

**架构设计**：

```
BrowserSession.navigate() / BrowserSession.interact(click/dblclick)
  ↓ Navigator.goto() / Interactor.interact()
  ↓ _handle_captcha_if_detected()
  ↓   detect_captcha(page) — HTML 正则匹配
  ↓   [if blocking CAPTCHA detected]
  ↓   CaptchaCoordinator.handle_captcha()
  ↓     → publish CAPTCHA_DETECTED event
  ↓     → CaptchaSolver.solve() (asyncio.wait_for + timeout)
  ↓     → publish CAPTCHA_RESOLVED / CAPTCHA_TIMEOUT event
  ↓   [resume flow]
```

**检测机制**（两层）：
- **Tier 1（高置信度）**：任意页面大小均触发，匹配 Cloudflare Challenge、Turnstile、PerimeterX、DataDome、Kasada、Akamai、Imperva
- **Tier 2（短页面）**：仅页面 < 10KB 时触发，匹配 "Checking your browser"、reCAPTCHA/hCaptcha（短页面上意味着是拦截页而非嵌入式组件）

**可插拔求解器**（Protocol 模式）：
```python
class CaptchaSolver(Protocol):
    async def solve(self, captcha_info: CaptchaInfo, page: Page) -> CaptchaSolveResult: ...
```

- **ManualSolver**（默认）：轮询页面检测 CAPTCHA 消失，支持 Local/Tauri/SaaS 部署
- 第三方求解器（2captcha、CapSolver 等）可无依赖实现此 Protocol

**状态机**：`NONE → DETECTED → SOLVING → RESOLVED | TIMEOUT`

**自动升级（可选引擎已安装时）**：
如果检测到高强度拦截（如 Cloudflare）且 `CaptchaCoordinator` 返回 `TIMEOUT` 或无法解决，且当前引擎为 `Chromium`，`BrowserSession.navigate` 会自动在底层触发 `restart(engine=CAMOUFOX, restore_url=False)`，切换至 Camoufox 并重新发起单次导航，成功后将结果返回给 Agent。这一过程对大模型透明，节省推理 Token，且规避了引擎切换过程中的双重导航（Double Navigation）死角。Camoufox 未安装、或当前是接入的真实浏览器时，`restart()` 在关闭任何东西之前就拒绝（`EngineUnavailableError`），`navigate` 转为 `BROWSER_CAMOUFOX_UNAVAILABLE` 并引导 Agent 调用 `browser_ask_human_tool` 或换源；预检通过但启动失败时，会话回滚到原引擎后返回同一错误。

**终端挑战硬停机 (Terminal Challenge Hard-Halt)**：

当 CAPTCHA 检测 + CAMOUFOX 自动升级 + 人类接管（HITL）均失败后，`navigate()` 通过 `ToolError` 结构化异常明确通知 Agent：

```
ToolError(
  error_code="BROWSER_TERMINAL_CHALLENGE",
  message="[TERMINAL_CHALLENGE] Navigation to example.com blocked by unsolvable cloudflare verification challenge.",
  user_hint="Do NOT retry navigation to this domain — it will fail again. Report this to the user and suggest alternatives."
)
```

**终端挑战记忆 (Terminal Challenge Memory)**：
- 首次失败后，域名被记录到 `BrowserSession._terminal_challenges` 内存字典。
- 后续导航同一域名时，命中缓存立即快速失败（跳过 240s 的检测+求解+升级超时），返回 `BROWSER_TERMINAL_CHALLENGE_CACHED` ToolError。
- TTL 10 分钟，过期后自动清除，允许 re-attempt（网站可能已移除验证）。
- 轻量实现：无 LRU 库依赖，纯 `dict[str, float]`，单 session 生命周期内域名数有限，无内存泄漏风险。

**设计优势**：
- 与 `LoopGuard`（agent/security/guards/loop_guard.py）协同：LoopGuard 限制总重试次数，Terminal Challenge Memory 将每次重试的时间成本从 240s 降为一次缓存命中后的立即失败。
- `CaptchaHandleResult` 结构化返回（protocols.py）提供类型安全的 CAPTCHA 处理结果判断。

**前端集成**：通过 `CAPTCHA_DETECTED / CAPTCHA_RESOLVED / CAPTCHA_TIMEOUT` 三种 SSE 事件，前端渲染为 ProgressItem 状态卡片。

---

### 14. Code-as-Action 脚本执行引擎

**设计目标**：打破单步工具调用的性能瓶颈（网络延迟、LLM 推理延迟），允许 Agent 生成并执行包含多个动作的 Python 脚本。

**架构设计**：
- **隔离的 worker 进程**：脚本由 `tools/script_runtime.py` 交给 Pydantic Monty 的 worker 子进程执行，从不在宿主解释器里运行（不使用 `exec`）。worker 有自己的堆，没有文件系统、网络与宿主对象；`import`、语法错误与没有任何语句的脚本（空脚本、全空白、只有注释）在运行前由 `vet_script` 拒绝，它也拒绝解析器无法接受的文本（孤立代理字符、嵌套过深的表达式）。脚本原文交给 Monty 运行（只统一换行），不做改写：顶层 `await`、`return` 可用，`session`、`refs` 已绑定，多行字符串里的内容（例如交给 `evaluate` 的 JS）原样到达步骤；与「函数体」字面不同的只有两处：辅助函数改写脚本里的名字用 `global`（不是 `nonlocal`），脚本第一行不能带缩进。这是解释器级（语言层）的隔离，不是操作系统级的：worker 与宿主以同一用户运行。
- **只有两步**：脚本里的 `session` 是 `ScriptSession`，只暴露 `interact(action, ref, text)` 与 `evaluate(expression)`，宿主侧的 `BrowserSession`、Playwright 页面与上下文都够不着，所以没有需要扫描的「特权 API」。`interact` 与 `browser_interact_tool` 同一动作集，`evaluate` 回到 `BrowserSession.evaluate`，同样先过 JS 评估闸门，并在挂了域名白名单的上下文里带着白名单的策略运行（见 §10「智能体自己的脚本」）。
- **有界**：墙钟 60 s（`asyncio.wait_for`）、worker CPU 时间 5 s（Monty 的 CPU 时钟在等浏览器步骤时暂停，慢页面不占额度）、worker 内存 64 MB、输出 20000 字符（超出截断并注明）。脚本因超时、出错或被止步而结束时，仍在进行的步骤被取消，不会在脚本结束后继续操作页面。
- **流式输出**：`print` 的输出在脚本的下一步之前经 `session.notify_progress` 推送到前端控制台，最终输出也作为工具结果返回。
- **ARIA 映射**：脚本中直接使用 `await session.interact("click", "e1")`，引用就是浏览器给元素的句柄，底层按 `aria-ref=e1` 定位；`refs` 是 ref ID 到 `{role, name}` 的映射。
- **模型可见契约**：工具描述 `_TOOL_DESCRIPTION` 写明脚本是 `async def (session, refs)` 的函数体、`session.interact` 与 `browser_interact_tool` 同一动作集、`refs` 是 ref ID 到 `{role, name}` 的映射、`print()` 输出即返回值、不可 import 也没有 `open`，以及超时秒数；超时秒数取自常量 `_SCRIPT_TIMEOUT_S`，描述与 `asyncio.wait_for` 共用同一个值。模型只看得到这段描述，`args_schema` 的类文档不会发送，因此不写；`tests/toolkits/browser/tools/test_execute_script_description.py` 同时守住这条描述与「浏览器工具的 `args_schema` 类不带文档」。描述还写明：每一步按其单步工具的权限判定，被拒绝或需要人工批准的步骤使脚本停止。
- **运行时缺失**：`browser` extra 里的 `pydantic-monty` 没装，或平台没有它的 worker（Windows ARM64），或 worker 起不来时，工具照常注册，每次调用返回「运行时不可用」并建议改用 `browser_interact_tool` 的 `steps[]`，绝不退回进程内执行；其余浏览器工具不受影响。桌面安装包随带 worker（见桌面端 `DESKTOP_RELEASE_SYSTEM.md`）。

**核心优势**：
- **隔离**：模型写的代码在独立进程的解释器里运行，碰不到宿主的内存、环境变量与文件；它在浏览器侧的全部能力是两个由闸门把守的步骤。
- **批量**：一次调用跑完多步，省掉每步一次的 LLM 往返。
- **与启动模式无关**：`LAUNCH`、`CONNECT`、`AUTO` 下都一样，步骤经 `BrowserSession` 执行，不依赖额外的 CDP 端口。

---

### 15. 动作与验证一体化 (Action-Verification Fusion)

**设计目标**：解决大模型操控浏览器时常见的“幻觉执行”（以为点击成功但实际被遮挡，或以为导航成功但实际遇到验证码拦截），赋予 Agent 人类级别的视觉纠错能力，同时避免独立调用视觉工具带来的高昂延迟和 Token 成本。

**架构设计**：
在 `browser_navigate_tool`、`browser_interact_tool` 和 `browser_execute_script_tool` 中提供 `verify_goal` 参数。当 Agent 传入该参数时，系统自动触发**三层极速视觉漏斗**：

1. **Layer 1: DOM 突变拦截**：当前未启用（`vision_verifier.py` 保留层号；视觉变化由 Layer 2 的截图哈希覆盖）。
2. **Layer 2: 像素哈希校验（dHash）**：利用现有的 `FastComparator`，如果动作前后截图的哈希相似度 ≥ 99%，在调用视觉模型之前就结束漏斗，只回复「未能确认」并要求先取一次新快照：哈希看不见小改动（长表里删一行），不能据此判动作失败，否则主控 Agent 会把已生效的动作再做一遍。
3. **Layer 3: 轻量级视觉打分**：只有通过前两层，才将新截图和 `verify_goal` 发给后端的轻量级视觉模型（如 GPT-4o-mini）。如果打分 < 4，将视觉模型的“失败理由”（如：“被弹窗遮挡”）作为纯文本返回给主控 Agent。

**核心优势**：
- **保护缓存**：主控 Agent 只接收纯文本失败理由，绝对保护了主模型的提示词缓存（Prompt Cache）。
- **极速低本**：后端毫秒级自动完成验证，省去了一整轮大模型对话的时间，前两层漏斗省下了大量 Vision Token 费用。
- **高鲁棒性**：动作是否生效由页面证据裁定（DOM 变化、像素差异、视觉打分），被遮挡或被拦截的动作在当次调用内就带着失败原因返回，主控 Agent 可以立刻改路，而不是带着“幻觉执行”继续走下去。

### 16. 失效引用：明确失败，不猜测

**设计目标**：引用要么指向它当初给出的那个元素，要么明确失败，绝不静默落到另一个元素上。按位置、名称或坐标「猜」一个替身，在页面变动后可能点到另一个按钮（删除、支付……），后果由用户承担，所以不做。

**机制**：
- **绑定而非匹配**：`Interactor` 用 `page.locator("aria-ref=…")` 定位。引用由浏览器绑定到元素本身，元素还在就找得到，不依赖它的位置、名称或第几个。
- **元素不在就失败**：元素在 800 ms 内没有挂在文档里，抛 `RefNotFoundError`，附诊断：当前表里的可用引用、与目标相邻的上下文引用，页面地址变了时提示重新快照。页面此时的任何元素都不会被点到。
- **被遮住也失败**：被打开的浮层遮住的控件（引用来自浮层打开前的快照）抛 `RefBlockedError`，在页面被触碰之前就拒绝；先处理浮层，再重新快照。
- **模型的下一步**：重新快照，用新快照里的引用。表只增不减（§3），元素还在时旧引用本来就有效，中间取过区域快照也一样（§3）；失败只发生在元素真的没了的时候，或元素的角色、名称变了之后又取过快照（浏览器给它发了新引用）。

---

### 17. Human Takeover (人类接管工具)

**设计目标**：当 Agent 遭遇无法自动化的场景（2FA、短信验证、支付网关、手写签名、企业 SSO MFA 推送等）时，主动暂停执行并请求用户完成浏览器操作。

**架构设计**：

```
Agent 推理 → browser_ask_human_tool(reason="请输入短信验证码")
  ↓ dispatch_custom_event("browser_takeover_requested", payload)
  ↓ langgraph.types.interrupt(hitl_payload)  ← Agent 暂停
  ...
Frontend ← SSE: browser_takeover_requested (includes is_managed from runtime pool)
  ↓ setLoading(false) — 释放输入锁，允许 Done 触发 resume（与 APPROVAL_REQUIRED 同模式）
  ↓ is_managed=false → in-chat 横幅（引导用户在本地 Chrome 完成）+ Done/Skip
  ↓ is_managed=true → auto-open VNC/noVNC 面板 + reason 通知条
  ↓ auto_detect_completion=true → 隐藏 Done/Skip，显示 CAPTCHA 自动处理进度
  ↓ SSE 丢失时：consumeStream finally → recoverPendingApprovals → openApproval
  ↓ ApprovalRegistry payload 含 messageId；activateBrowserTakeover / resolveBrowserTakeoverMessageId SSOT
  ↓ chatId 匹配：store chatId 或 URL pathname（isActiveChatForTakeover）
  ↓ 用户完成操作后点 "Done"（或 CAPTCHA 自动完成后后端发 completed）
  ...
Frontend → POST /agents/agent-stream { resume_value: { action: "completed" } }
  ↓ sendMessage resume 路径：`resumeValue` 跳过 loading/isProcessing 守卫（stream 暂停期间 loading 仍为 true）
  ↓ managed 模式同步 POST /webui/vnc/resume
  ↓ Command(resume=resume_value) → interrupt() 返回 user_response
  ↓ dispatch_custom_event("browser_takeover_completed")
  ↓ Agent 恢复执行，截图观察当前页面状态
```

**核心特性**：
- **Agent 主动触发**：不是被动等待超时，而是 Agent 智能判断何时需要人类介入
- **统一 HITL 机制**：复用 LangGraph `interrupt()`/`Command(resume=...)` + SSE agent-stream resume，零额外基础设施
- **双路径 GUI**：`is_managed=false`（CDP/extension）→ `ExtensionTakeoverBanner`（不 POST VNC）；`is_managed=true`（sandbox launch）→ VNC 面板自动弹出（SaaS VncProxy / Local localhost:6080）
- **CAPTCHA 统一体验**：`CaptchaCoordinator` 检测到 CAPTCHA 时触发 `browser_takeover_requested`（`auto_detect_completion: true`），无论解决成功或失败均触发 `browser_takeover_completed` 关闭 takeover UI（载荷含 `success` 字段）
- **零 Prompt Cache 影响**：tool 返回纯文本摘要（用时、URL 变化、页面标题），不影响主模型缓存

**实现位置**：`tools/takeover.py` → `create_takeover_tool(session)`

#### 17.1 用户主动接管（User Control）

与上面「Agent 请求人类」相反：用户在 Agent 运行中自己动手操作浏览器（点开 Jump In / 接管按钮）。浏览器是否被人占用是**进程级单一事实** `UserControl`（`utils/runtime/user_control.py`：`held` + 每次交还 +1 的 `generation`），会话只**读**不被**推**：新建、缓存、池化、子 Agent 的会话自动一并被围栏，无需枚举。

- **围栏在工具层**（`tools/user_control_gate.py`，位于取消边界之内）：人占用期间，除 `browser_ask_human_tool` 外所有浏览器工具等待（含只读工具——此时截图会带出用户正在输入的内容）；等待超过 600s 抛 `UserTakeoverTimeoutError`，宁可锁住也不在人背后动手。Stop 结束一切对人的等待：等待原语 `UserControl.wait_released` 自身与运行的取消令牌赛跑（浏览器工具另有取消边界，桌面工具由围栏的 `cancelled_result` 返回「未执行」提示，见 `computer_use/_ARCH.md` §14）。
- **交还后先看再动**：`browser_interact_tool` / `browser_execute_script_tool` 在模型成功执行 `browser_snapshot_tool` 之前返回固定提示（请重新 snapshot，并按页面现状决定，对方可能已完成其中一部分），不执行；在接管期间就已排队的动作一律不执行（模型没看到过新页面）。只有 snapshot 算「重新看过」：它是唯一会交回新 ref 的调用，`browser_inspect_tool` / `browser_extract_tool` / `browser_navigate_tool` / `browser_manage_tool` 只等待——读完文本后用旧 ref 点击，ref 仍会按角色加名称命中人换过的页面（实测：购物车页取 ref，人跳到支付页，extract 后旧 ref 点中了支付页的同名按钮）。`snapshot()` 在观察过期期间强制整树（`diff=False`），diff 会掩盖用户的改动。
- **脚本跨越接管**：`browser_execute_script_tool` 一次调用内含多步 `session.interact`，工具围栏只在启动前把关一次。脚本以启动时模型已观察的交还代数为基准运行（`planned_against`），之后任一会话级步骤在等待结束后发现代数已变（人用过页面），即抛 `UserTakeoverDuringScriptError` 停止脚本，输出注明此前步骤已执行；脚本里只有 `interact` 与 `evaluate` 两步、没有 `snapshot`，不存在脚本内自行续期，需模型重新观察后重跑。脚本总预算 60s，更长的接管会因超时终止而不是续跑。每一步在执行前还按其单步工具的权限判定（`ScriptStepPolicy`，服务端按会话的安全配置构造；未提供时拒绝每一步）：拒绝抛 `ScriptStepDeniedError`，需要人工批准抛 `ScriptApprovalRequiredError`，两者都在该步之前停止脚本；输出注明已完成的步骤（只列动作与序号，不含文本与脚本源）。
- **`browser_ask_human_tool` 豁免**：它是模型把浏览器交给人的入口，且 LangGraph `interrupt()` 恢复时会重跑该工具。
- **围栏边界**：只拦模型能调用的工具，不拦 Agent 自己用 bash 起的进程；`UserControl` 是进程内状态，不支持多进程部署。
- **谁置位**：由宿主调用 `get_user_control().acquire()/release()`（Server 的 `/webui/vnc/takeover`、`/resume` 经 `TakeoverCoordinator`，用户端 30s 心跳续租，300s 无心跳自动交还）。Harness 不含任何路由。

---

### 18. Browser Live Co-View (WebUI Inspector SSE)

**设计目标**：Agent 执行 `browser_navigate` / `browser_snapshot` / `browser_interact` 时，WebUI Browser Inspector 实时展示截图与 ARIA ref 叠加层，无需 TOOL_END REST 轮询。

**架构设计**：

```
BrowserSession.navigate/snapshot/interact
  ↓ BrowserSessionViewMixin._publish_inspector_view (300ms throttle)
  ↓ capture_browser_view_update_data (view_update_payload SSOT)
  ↓ progress_sink.emit({ type: browser_view_update, data: { screenshot_base64, refs, page_url, ... } })
Frontend fileDiffEvents handler
  ↓ useBrowserInspectorStore.updateViewData(sourceChatId) — no auto openPanel
Frontend toolLifecycleEvents TOOL_START (browser_*)
  ↓ openPanel only when stream chatId === foreground chatId
Frontend BrowserLiveView / Toggle
  ↓ render scoped view when viewData.sourceChatId === active chatId
Manual refresh: GET /webui/browser/snapshot?chat_id=<active chat>
  ↓ collect_browser_snapshot_payload(chat_id) → same payload builder
```

**核心约束**：
- SSE 推送为主路径；REST snapshot 仅用于手动刷新与 mobile takeover
- SSE 更新 viewData 时不强制 openPanel；`browser_*` TOOL_START 仅在前台 chat 匹配时 openPanel
- `viewData.sourceChatId` 与前台 chatId 不一致时不渲染截图（多 pane 隔离）
- `get_active_browser_session(session_id)` 必须带 chat_id，避免多 chat 并行时串会话
- `capture_browser_view_update_data` 内部 snapshot 使用 `publish_inspector_view=False`，避免嵌套双 emit
- 与 Desktop Inspector 对齐：desktop 工具（`desktop_snapshot_tool` 除外）在 TOOL_END 只读智能体的注册表（`source=registry`，叠在当前屏幕上），不重新抓取前台

**Desktop Inspector 对称（WebUI SSE + 多 pane 隔离）**：

```
DesktopSession desktop tools
  ↓ progress_sink.emit({ type: desktop_view_update, data: { screenshot_base64, refs, app_name, ... } })
Frontend fileDiffEvents handler
  ↓ useDesktopInspectorStore.updateViewData(sourceChatId) — no auto openPanel
Frontend toolLifecycleEvents TOOL_END (desktop_* except desktop_snapshot_tool)
  ↓ fetchSnapshot(true) = GET /webui/desktop/snapshot?source=registry&chat_id=… (the agent's registry over the current screen; no new capture) only when stream chatId === foreground chatId
Frontend DESKTOP_CONTROL_APPROVAL_REQUEST
  ↓ openPanel only when stream chatId === foreground chatId
Frontend DesktopLiveView / Toggle + visual approval consumers
  ↓ selectScopedDesktopViewData(viewData, active chatId)
Manual refresh: GET /webui/desktop/snapshot?source=live&chat_id=… (a new capture under the session's action lock; tags sourceChatId with foreground chat)
```

**实现位置**：
- Browser：`session/browser_session_view_mixin.py`、`session/view_update_payload.py`；server `app/services/agent/browser_snapshot.py`；frontend `useBrowserInspectorStore.ts`
- Desktop：frontend `fileDiffEvents.ts` / `useDesktopInspectorStore.ts` / `toolLifecycleEvents.ts`；harness desktop session DESKTOP_VIEW_UPDATE emit

---

## 使用示例

### 基本用法

```python
from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.pool import ContextType, get_global_browser_pool

# 获取全局浏览器池（首个调用者的参数即池的配置；只想看池是否存在用 peek_global_browser_pool()，应用退出时 await shutdown_global_browser_pool()）
pool = get_global_browser_pool()
await pool.warmup()

# 创建会话
session = BrowserSession(pool, ContextType.AGENT)

# 使用
await session.new_tab()
await session.navigate("https://example.com")
snapshot = await session.snapshot()  # snapshot.aria_tree 是模型读到的文本，snapshot.refs 是可操作的引用
ref = next(ref for ref, info in snapshot.refs.items() if info.role == "button" and info.name == "More information")
await session.interact("click", ref)
text = await session.extract_text()
await session.close()
```

---

## 代码清单

### 核心文件结构

```
browser/
├── captcha/
│   ├── protocols.py — CaptchaType, CaptchaStatus, CaptchaInfo, CaptchaSolveResult, CaptchaSolver Protocol, CaptchaHandleResult
│   ├── detector.py — 页面级 CAPTCHA 检测（HTML 正则，两层模式）
│   ├── coordinator.py — CAPTCHA 协调状态机（asyncio.Event 暂停/恢复）
│   └── manual_solver.py — 默认手动求解器（轮询检测 CAPTCHA 消失）
├── wait/
│   ├── __init__.py — 门面（wait_for_page_ready + settle_after_action + capped_note + WaitStrategy/WaitMetrics）
│   ├── _impl.py — 4 种策略实现（networkidle/dom_stable/smart/hybrid + spa_stable）
│   ├── _action_settle.py — 动作之后的等待（只等动作自己发起的请求，上限 3 s）
│   ├── _types.py — 类型定义（WaitStrategy、WaitMetrics、DOMStableResult）
│   └── _dom_stable_js.py — DOM 稳定性检测 JS 生成器（含 Shadow DOM）
├── tools/
│   ├── __init__.py — 8 LangChain @tool 导出与 create_browser_tools 工厂
│   ├── navigate.py — browser_navigate_tool
│   ├── snapshot.py — browser_snapshot_tool
│   ├── interact.py — browser_interact_tool（含 Semantic DOM Guard）
│   ├── extract.py — browser_extract_tool
│   ├── manage.py — browser_manage_tool
│   ├── download_actions.py — download_url / list_downloads 的结果、点击（元素或坐标）与导航到文件之后的下载汇总、动作应答之后才落定的下载提示（文件名与原因按不可信内容包装）
│   ├── execute_script.py — browser_execute_script_tool（模型可见的脚本契约、`planned_against` 基准、每一步的 `step_policy` 判定、`verify_goal`；脚本交给 script_runtime）
│   ├── script_runtime.py — 脚本运行时（Monty worker 桥：只暴露 interact / evaluate 两步，墙钟 / CPU / 内存 / 输出上限，取消在途步骤，接管与审批止步）
│   ├── takeover.py — browser_ask_human_tool（人类接管，LangGraph interrupt + extension 横幅 / managed VNC）
│   ├── user_control_gate.py — 用户接管围栏（人占用期间工具等待，交还后动作须先重新观察）
│   ├── cancel_boundary.py — Stop 感知边界（工具调用与取消令牌赛跑，卡死时恢复标签页并返回 CANCELLED_RESULT；非 Stop 取消与 Playwright driver 退出同样自愈；一次性重置提示；动作应答之后才落定的页面发起下载在之后的应答里告知一次）
│   ├── inspect.py — browser_inspect_tool
│   ├── _semantic_risk.py — 语义 DOM 风险分类（浏览器动作前置 + JS eval 模式；元素词典 SSOT 上移至 core/security/detection/semantic_risk.py，与桌面语义门共享）
│   └── common.py — 工具共享工具函数
├── pool/
│   ├── browser_pool.py — GlobalBrowserPool（全局调度中枢：池状态、构造与预热，行为由下面几个 mixin 组成）
│   ├── pool_acquisition.py — PoolAcquisitionMixin（取页 / 还页 / 销毁上下文；取页撞上 Playwright driver 退出时踢掉死浏览器后重试一次）
│   ├── pool_scheduling.py — PoolSchedulingMixin（每个引擎与启动模式一个启动器、最空闲浏览器选择）
│   ├── pool_lifecycle.py — PoolLifecycleMixin（30 秒后台循环、关闭、热更新；driver 不答复的关闭只等 5 s、不取消；关闭撞上 Playwright driver 已退出时结束该浏览器的进程）
│   ├── pool_diagnostics.py — PoolDiagnosticsMixin（stats / health / 页面归属 / 撤销登录时的上下文清单）
│   ├── page_acquisition.py — PageAcquisition（取页途中被取消或失败时归还许可与已取出的页面）
│   ├── browser_launcher.py — BrowserLauncher（Chromium 启动前 sanitize_env + Camoufox 启动前就绪闸门 + 启动与 CDP 连接遇到 Playwright driver 进程消失都换新 driver 再重试；每个 driver 一个令牌，启动的 Chromium 都带着它，driver 已死时据此结束它留下的浏览器）
│   ├── driver_connection_guard.py — 丢弃 driver 在客户端已丢弃的对象之下发来的创建，防止 patchright 客户端的消息循环就此结束（启动 driver 之前装上）
│   ├── driver_leftovers.py — 已死 Playwright driver 留下的浏览器：driver 令牌（`DRIVER_ENV_VAR`）与按令牌结束浏览器主进程（`terminate_driver_browsers`，SIGKILL，不抛异常）
│   ├── chromium_install.py — Zero-config Chromium 自动安装 with CDN mirror fallback（同一时刻只装一次，失败后冷却）
│   ├── camoufox_availability.py — Camoufox 就绪探针（不下载；启动器 / restart 预检 / Doctor 共用）
│   ├── camoufox_launch.py — Camoufox 启动（指纹持久化 + 损坏自愈）
│   ├── context_factory.py — ContextFactory（Context 工厂；新建的上下文默认不接受下载、默认校验证书，运营方经 `BrowserConfig.ignore_https_errors` 放开）
│   ├── emulation.py — 浏览器环境仿真配置（含移动设备五维字段）
│   ├── device_profiles.py — 精选移动设备 profile 注册表（含 landscape 横屏视口）
│   ├── crash_watchdog.py — 崩溃看门狗（浏览器级 CDP 探针优先，池内页面第二意见；Playwright driver 已退出的浏览器不问页面直接判死，页面获取撞上它时按需巡检一次再重试；页面崩溃只为在用页面归还许可）
│   └── page_pool.py — PagePool（只发放健康页面）
├── diff/
│   ├── types.py — ComparisonResult Protocol + FastComparisonResult + AccurateComparisonResult
│   ├── fast_comparator.py — FastComparator（dHash，~2ms）
│   └── accurate_comparator.py — AccurateComparator（Canvas API，~100ms）
├── snapshot/
│   ├── aria_types.py — 数据类型定义（AriaNode / EnhancedNode / RefInfo / BBox）
│   ├── aria_acquisition.py — Layer 1 与唯一入口 capture_page_snapshot：整页原生 ARIA 文本、密码与凭据填入值脱敏、浮层标记
│   ├── aria_parser.py — Layer 2：原生文本逐行解析与元素标签（node_label）
│   ├── aria_roles.py — 角色分类与 scope 可寻址规则
│   ├── aria_enhancer.py — Layer 3：可寻址引用、[blocked] 标记、悬停提示、页面绝对坐标框
│   ├── aria_renderer.py — Layer 4：原生记法渲染、compact、token 预算
│   ├── element_detectors.py — 页面侧探测（浮层及其内部引用、悬停子菜单）
│   └── detector_scripts.py — 探测器的浏览器侧脚本常量
├── session/
│   ├── browser_session.py — BrowserSession 聚合根（组合各 mixin；自身承载 snapshot/inspect、ref 查询、进度通知、统计）
│   ├── browser_session_navigation_mixin.py — navigate / 重试 / 引擎升级 / 卡死页面自愈衔接
│   ├── browser_session_tab_mixin.py — new_tab / close_tab / recover_active_tab（卡死标签页替换）
│   ├── browser_session_captcha_mixin.py — CAPTCHA 检测与人类接管等待
│   ├── session_host.py — 会话 mixin 的类型化宿主契约（仅类型检查期存在，运行时为 object）
│   ├── browser_session_extraction_mixin.py — 内容提取、vision fallback、截图对比
│   ├── browser_session_page_mixin.py — viewport、dialog、evaluate、emulate_device 等页面级 API
│   ├── browser_session_interaction_mixin.py — interact（ref 操作）/ interact_at（坐标操作）及可选视觉校验
│   ├── browser_session_download_mixin.py — download_url（与导航同一套 URL 判定；返回保存结果，不保留则抛带原因的 DownloadError）/ 下载记录、页面发起下载的拒绝记录与尚未告知的下载结果读取
│   ├── browser_session_persistence_mixin.py — SessionVault 持久化 API
│   ├── browser_session_recording_mixin.py — trace/HAR 录制控制
│   ├── takeover/ — 会话级接管等待（人占用时等待，脚本跨越接管时停止）及其两个错误
│   ├── tab_controller.py — TabController
│   ├── snapshot_manager.py — SnapshotManager（一次页面级捕获 + 增量 diff）
│   ├── ref_table.py — RefTable（按文档累积的引用表、blocked 引用）
│   ├── snapshot_result.py — SnapshotResult（树、引用、元信息、diff、blocked、文档身份）
│   ├── snapshot_diff.py — 渲染文本的逐行语义 diff
│   ├── interactor.py — Interactor（15 ref 操作分发 + 失败诊断；行为由以下 mixin 组合）
│   ├── interactor_scroll_mixin.py — 滚轮拟人化滚动（ScrollHumanizeMixin + _parse_scroll_params）
│   ├── interactor_scroll_targeting_mixin.py — CAREFUL 交互前置滚动目标居中（ScrollTargetingMixin）
│   ├── interactor_click_mixin.py — 贝塞尔鼠标点击轨迹 + 不可达守卫（ClickInteractMixin）
│   ├── interactor_coord_mixin.py — 坐标交互（interact_at，7 操作，CoordInteractMixin）
│   ├── ref_metrics.py — ref 失败统计与诊断行为（RefNotFoundMetrics + RefDiagnosticsMixin）
│   ├── extractor.py — Extractor（文本 / 截图 / PDF / 视觉内容；媒体 URL 提取委托 media_extractor）
│   ├── media_extractor.py — 页面图片 / 视频 / 音频 / 预览图 URL 提取（每帧一段脚本，跨帧去重）
│   ├── structured_extractor.py — LLM + JSON Schema 结构化提取
│   ├── page_analyzer.py — 两阶段快照架构
│   ├── session_persistence.py — SessionPersistence
│   ├── network/ — 网络记录器：CDP 请求记录（编号、结局、页面作用域、懒加载响应体、长响应体落 vault）与驱动事件请求日志
│   ├── web_vitals.py — 一次性 Core Web Vitals 采集与分级建议
│   ├── device_emulator.py — 运行时 CDP 移动设备仿真（三连注入 + 会话一致性 + DeviceRegistry 协议）
│   ├── vision_verifier.py — 三层视觉验证
│   ├── dialog_manager.py — JS dialog 生命周期
│   └── download/ — 文件下载：DownloadConfig（下载目录与它所在的受信根 `confined_to`（均必填）、体积上限、配额、超时、并发、扩展名白名单、页面发起下载的放行策略；传给 BrowserSession 即开启下载支持，未传则会话没有下载管理器，其浏览器上下文不接受任何下载）、DownloadManager（任何下载，显式请求的和页面自己发起的，先核对来源地址再落盘；被拒的取消并删除，处理完毕的下载不在浏览器里留副本，放弃的请求中止其导航）、DownloadStorage（读浏览器已下载完成的那一份、独占创建的唯一文件名、不跟随链接地落盘、目录配额）、DownloadOutcomes（已保存文件、被拒记录，以及尚无应答告知过的页面发起下载结果：每个结果只告知一次）、记录与 DownloadError
├── utils/
│   ├── navigation_recovery.py — 导航失败的恢复建议（按状态码与 Chromium 错误文本生成，含 `net::ERR_CERT_*` 证书被浏览器拒绝的专门步骤）
│   ├── page_health.py — 浏览器/页面健康原语（abort_pending_navigation / probe_alive / probe_browser_alive / is_driver_closed_error（含原因链）/ close_page_bounded / detach_cdp_bounded / PageUnresponsiveError / DriverClosedError）
│   └── page_screenshot.py — 页面截图的唯一出口（时限、同页单飞、逐 frame 密码遮罩、frame 消失时重试；超时抛 ScreenshotUnavailableError，不取消驱动里的调用）
├── domain_filter/ — 四层域名过滤（CSP + HTTP + 主线程硬化 + CDP）；支持 allowlist + 用户 blocklist
├── session_vault/ — 加密 Session 存储（AES-256-GCM 读写、TTL 过期清理、列表与 Metrics）
├── navigation/ — Navigator（节流 + 熔断 + 智能等待）与文档级 SSRF 守卫，供 BrowserSession 使用
├── spa_tracker/ — 页面侧 SPA 追踪器脚本：池建的每个上下文把它注册为 init script（路由、Fetch/XHR 编号、手势标记、渲染静止）
├── action_capture/ — 与智能体无关的 DOM 动作录制器：把点击、输入、选择、按键、导航记成结构化的 ActionStep 序列，供服务端的浏览器技能录制向导使用
├── domain_skills/ — 域名可执行技能：manifest 描述的内置 Python 工具，经 `browser_manage_tool` 的 `run_site_tool` 调用（工具来自静态注册表，不从磁盘或用户目录加载）
├── doctor/ — Browser Doctor：启动前诊断（依赖、配置、环境、浏览器可启动性），以及先预演再执行的残留进程与残留目录清理
├── assets/ — 随包分发的静态数据（`ad_domains.txt`：广告与跟踪域名黑名单，由 `domain_filter/ad_domains.py` 读取）
├── observability.py — 视频录制配置与清理（非报告页的录像在会话结束时删除）、进度通知
├── process_owner.py — 浏览器进程归属戳（`MYRM_BROWSER_OWNER=<pid>:<start_ms>`）与 `read_owner_state`
├── recording_manager.py — 统一的录制管理（生命周期与文件管理）
├── url_routing.py — 私网与公网混合导航的 URL 路由（沙箱模式下私网地址走 Extension Bridge 回退）
├── __main__.py — 浏览器工具包诊断的命令行入口
└── exceptions.py — 异常类型
```

本树只列主要文件与子包，每个目录的完整文件清单见它的 `_ARCH.md`；设计上遵循 SOLID 与单一职责，按职责拆成模块化的子包。

---

## 参考资料

- [Patchright 官方文档](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright)
- [Playwright ARIA Snapshot](https://playwright.dev/docs/aria-snapshots)
