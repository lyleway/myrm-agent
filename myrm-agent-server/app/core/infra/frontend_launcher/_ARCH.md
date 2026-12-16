# app/core/infra/frontend_launcher 子包架构

Next.js standalone 前端启动器。按阶段拆为环境检测、资源准备、端口/健康检查、进程生命周期；`app.core.infra.frontend_launcher` 导入路径不变。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合 `FrontendLauncher`、`launch_frontend`、`FrontendEnvironmentError`、检测/资源/端口函数与内部常量 | — |
| `common.py` | 辅助 | logger、服务端根/前端/standalone 路径（前端是服务端目录的兄弟目录）、前门钩子路径 `_FRONT_DOOR_PEER_HOOK`、Node 版本与超时/重启阈值、`_TOXIC_NODE_ENV_VARS`、standalone 目录解析、`FrontendEnvironmentError` | — |
| `checks.py` | 核心 | `check_node_environment`（版本校验）、`check_build_artifacts`（产物检查/按需构建）、`check_front_door_hook`（前门钩子存在性，缺失抛 `FrontendEnvironmentError`） | ✅ |
| `assets.py` | 核心 | `_ensure_symlink`、`ensure_standalone_assets`、`patch_nextjs_rewrites` | ✅ |
| `ports.py` | 辅助 | `find_available_port`、`_wait_for_health` | ✅ |
| `launcher.py` | 核心 | `_LogPrefixPipe`、`FrontendLauncher`（start/stop/monitor/ppid watchdog；`port` 给出实际绑定的端口，默认端口被占用时会换，`core.infra.frontend_port` 据此告诉手机链接前端在哪）、`launch_frontend` | ✅ |

## 说明

- 启动器对 6 个 helper 使用**模块限定调用**（`checks.check_build_artifacts` / `checks.check_front_door_hook` / `assets.ensure_standalone_assets` / `assets.patch_nextjs_rewrites` / `ports.find_available_port` / `ports._wait_for_health`），测试打桩点相应移到定义模块，避免 patch 静默失效。
- 前端以 `node --require <前门钩子> -e <wrapper>` 启动：钩子 `myrm-agent-frontend/scripts/front-door-peer-hook.cjs` 把真实 TCP 对端追加到 `X-Forwarded-For`，后端据此分清局域网设备与外网访客。钩子读源码树里的文件而不是 standalone 产物里的副本，所以钩子出现之前构建的产物同样生效；文件缺失时 `start()` 在拉起 node 之前抛错，不带钩子的前端不启动。真启动器拉起回显 `server.js` 的端到端测试与路径推导回归在 `tests/core/infra/test_frontend_peer_hook_wiring.py`，与桌面壳、`dev.ts`、`next.config.ts` 的引用一致性在 `tests/architecture/test_front_door_peer_hook.py`。
- 进程生命周期语义（重启上限、健康检查超时、毒性环境变量清洗）原样保留在 `launcher.py`。

## 依赖关系

- 上游：`subprocess` / `socket` / `urllib`、Node 工具链（`bun`/`next`）
- 下游：`app/startup/uvicorn_runner.py`（`launch_frontend`）
