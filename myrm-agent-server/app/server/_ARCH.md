# app/server 模块架构

FastAPI 服务器配置层。管理应用 lifespan（启动三阶段 + 优雅关闭）、全局异常处理和中间件注册。

**进程级启动**（`run.py` → `app/startup/*`）与 **运行时 lifespan** 分工见开源根 [ARCHITECTURE.md](../../ARCHITECTURE.md) 启动序图；`app/startup/_ARCH.md` 负责 env/锁/uvicorn，`app/lifecycle/_ARCH.md` 负责 Gateway/Cron/调度器。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `lifespan/` | 核心 | 应用 lifespan，按阶段分 5 个模块（state / startup / shutdown / app + 出口）：桌面 PATH 补全、Python 环境重置、配置迁移、checkpointer、隐私策略、自动续跑、并行启动任务（严格配对日志标签）、逆序关闭。见 [lifespan/_ARCH.md](lifespan/_ARCH.md) | ✅ |
| `status.py` | 核心 | 系统状态透传模块。记录如数据库降级、恢复等全局状态。 | ✅ |
| `warmup.py` | 核心 | 后台预热引擎（Phase 3：调度器、浏览器池、向量缓存、导入回滚 journal 恢复、已下线集成记忆数据清除、旧版插件技能记录清扫等非阻塞任务） | ✅ |
| `shutdown.py` | 核心 | 安全关闭辅助函数集（各组件的 safe_stop 封装；含 `safe_close_external_agent_pools`：关闭按 chat 复用的外部 CLI/ACP 运行时池，Gateway drain 之后调用；`safe_drain_compact_runs`：有界等待进行中的手动压缩运行做完，与 Gateway drain 并行、先于组件停止；`safe_close_model_transport`：有界等待地关闭模型传输层的共享 HTTP 客户端，在所有可能还调用模型的组件停止之后调用；`safe_close_terminals`：结束全部交互终端及其进程树，与其余组件的停止在同一批并行，免得后端退出后留下孤儿 shell） | ✅ |
| `exceptions.py` | 辅助 | 全局异常处理器（未捕获异常→HTTP 响应映射）：500 的错误信封与 `X-Trace-Id` 响应头用同一个请求 trace id（取自 `request.state`，该处理器运行在 `TracingMiddleware` 之外），日志同带该 id，用户拿到的 id 能直接在后端检索；404 处理器对结构化 `HTTPException.detail` 透传，避免丢失业务错误细节 | ✅ |
| `middlewares.py` | 核心 | FastAPI 中间件注册：TextSanitizer → Auth → Cache → MaxBodySize → CORS → PublicIngress → RevocationGuard（最后注册、最外层：撤销凭据时断开该类已建立的 WebSocket 与事件流；其外只允许不碰 `send` 的尾斜杠别名，登记点由 `tests/architecture/test_credential_revocation_single_exit.py` 固定） | ✅ |
| `runtime_dev_info.py` | 辅助 | 运行时监听端口与 dev 模式标记；health 暴露 `backend_port` + `webui_dev_port`（split_dev 固定 3000） | ✅ |
| `spa_static.py` | 核心 | Vite SPA 静态托管：`MYRM_FRONTEND_DIST_DIR` 或兄弟 `dist/` 目录；`assets/*` immutable、`index.html`/`sw.js` no-cache、客户端路由回退 index、后端命名空间返回标准 404；在全部 API 路由与尾斜杠别名之后挂载 `/` | ✅ |
| `stack_epoch.py` | 辅助 | 读取 `MYRM_STACK_EPOCH_FILE` 指向的 `stack-epoch.json`（含 `source_fingerprint`；变量未设置即无 epoch，打包客户端不会沿用开发栈的 epoch）；`GET /api/v1/health` 暴露 `stack_epoch`（Verification Plane epoch 探测） | ✅ |
