# services/system_service/

## 架构概述

无头 7×24 用户级常驻服务的安装、启停、状态、身份与体检。只做用户级单元（macOS `~/Library/LaunchAgents/com.myrm.agent.plist`、Linux `~/.config/systemd/user/myrm-agent.service`），不执行 sudo，不承诺 Windows 服务。服务由 `scripts/myrm _service-run` 前台 `exec` 到单进程 uvicorn，后端同端口托管预构建静态 SPA；`myrm start` 不是服务托管对象。

核心约束（代码为准）：

- **固定端口与单数据目录单宿主**：默认绑定 `127.0.0.1:25808`，服务模式禁用端口自动漂移和 `--skip-port-check`；`run.py` 复用 `server_lock.py` 的端口锁与数据目录锁，锁被占或端口不可绑按永久配置错误退出。多实例必须同时使用独立端口与独立数据目录。
- **服务身份由后端在获锁且绑定成功后自写自清**：`uvicorn_runner` 的 `_ServiceServer.startup` 在 uvicorn 完成 lifespan 与 socket 绑定后发布 `{data_dir}/service_owner.json`（schema/kind/pid/boot/started/host/port/data_dir/instance_id，0600 原子写）；`/api/v1/health` 仅对严格直连回环请求（回环 peer + 回环 Host + 无任何转发头 + `AdmissionPath.LOOPBACK_DIRECT`）附带同一组身份字段，反代/Tunnel/Tailscale Serve/Relay/带转发头请求一律不返回；优雅退出只在 `instance_id` 仍匹配时删除，崩溃遗留由 liveness 校验忽略并由下一代覆盖。PID 文件只作发现，不作授权；状态根统一走 harness `resolve_data_dir()`。
- **永久错误止损**：缺前端构建、锁冲突、固定端口被占、服务模式启用远程/跳过端口检查、缺依赖（ImportError）与 uvicorn 启动 SystemExit 等明确永久错误：systemd 退出 78（`RestartPreventExitStatus=78`）；macOS launchd 无此键，单元用 `KeepAlive.SuccessfulExit=false`（非零崩溃才重启），服务模式在 `MYRM_SERVICE_LAUNCHD=1` 下把永久错误按 0 退出以停止重试。其他通用运行时异常固定退出 1（瞬态非零），由 launchd `ThrottleInterval=10` / systemd `RestartSec=5` 拉起；`manager.install/start/restart` 启动后做短暂存活探针，立即退出不会盲返 0。
- **常驻日志零临时凭据**：服务模式拒绝远程绑定、强制无浏览器/无二维码，并在 `uvicorn_runner._setup_webui_mode` 不再生成或打印一次性入口链接；本机显式 `myrm service access` 通过后端回环 `POST /webui/auth/generate-setup-token` 按需签发入口，回退读取 `pending_setup.json` 时严格校验 `generation` 与当前管理员/签名密钥指纹一致（与 `temp_token.py` 代际口径一致）及有效期。显式远程需要另做鉴权与传输校验，本版不默认开启。
- **升级路径稳定**：单元只指向仓库 `scripts/myrm _service-run`，每次启动解析当前 `.venv/bin/python` 并 `exec` 到 `run.py`，`uv sync`/前端重建或更新仓库后解释器与脚本路径保持有效，静态资源仍由 `spa_static.resolve_frontend_dist_dir` 解析。启动失败或缺失 `.venv` 时 `_service-run` 同样按平台永久错误语义退出（launchd 0 / 其他 78）。
- **桌面共存**：受管服务进程命令行带 `--service`，桌面壳 `survivor_diag` 不得把它当自身幸存者强杀；桌面连入前必须用 `service_owner.json` 与回环 `/api/v1/health` 响应中的 `service_identity`（instance_id/pid/boot/started）交叉验证，未验证不接管。`remote_follow` 的布尔 defer 不充当归属证明。
- **体检口径**：`doctor` 同批交付 `myrm doctor`：服务单元状态、后端 `/api/v1/health/ready` 的 `ready` 与逐项 `checks`（不把 HTTP 200 当就绪）、Tailscale 只读探测、Cloudflare tunnel 状态、最近一份整实例备份年龄（受 `auto_backup` 设置/频率/失败记录约束）、数据目录磁盘水位；任一项失败逐项给修复建议并以非零退出。严格 7×24 红灯判定仅在服务已安装或显式 `myrm service doctor` 时执行；`scripts/myrm doctor` 以 `--auto` 运行，未安装服务的普通用户得到 SKIP、探测实际运行端口（owner 记录或 :8080/:25808）且不因默认关闭自动备份判红返 1。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出 ServiceManager/ServiceContext/ServiceError/平台解析 | ✅ |
| `models.py` | 核心 | 常量（label/unit/端口/EX_CONFIG）与 ServiceRecord、ServiceStatus、DoctorCheck、CheckStatus 契约与校验 | ✅ |
| `context.py` | 核心 | ServiceContext/OperationOutcome/ServiceError、平台探测与 CLI 参数/环境解析（纯配置层，无 I/O 写入与 OS 命令） | ✅ |
| `identity.py` | 核心 | 数据目录解析、service_owner.json 原子读写（0600）、同代清理、PID/boot/started 存活性校验、当前进程回环健康身份摘要 | ✅ |
| `units.py` | 核心 | launchd plist 与 systemd user unit 纯渲染、用户级路径与日志目录、已装单元端口回读 | ✅ |
| `manager.py` | 核心 | 仅有的 OS 状态变更层：注入式命令运行器执行 install/start/stop/restart/status/uninstall，不 sudo、不直接杀进程；状态解析与健康身份校验 | ✅ |
| `doctor.py` | 核心 | 六项主机体检与格式化，run_doctor 叠加既有浏览器诊断并汇总退出码 | ✅ |
| `exit_codes.py` | 核心 | 服务模式判定与永久错误退出码（systemd EX_CONFIG=78 / launchd 0） | ✅ |
| `cli.py` / `__main__.py` | 辅助 | `myrm service` 与 `myrm doctor` 的 argparse 入口与输出/退出码 | ✅ |

## 依赖方向

`api/health/router.py` 只读取 `identity.current_service_identity_summary`（回环请求）；`startup/uvicorn_runner.py` 在服务模式发布/清理身份；`startup/server_lock.py` 接受失败退出码参数；`run.py` 负责服务模式校验与固定端口；`scripts/myrm` 只做解释器解析与 `exec`。`manager.py` 调用 `units.py` 与 `identity.py`，`doctor.py` 调用 `manager.py` 并读取 `instance_archive/auto_backup/`、`remote_access/tailscale_service.py`；本目录不反向依赖 API 路由或桌面端。
