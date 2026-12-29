# api/ 模块架构

## 架构概述

FastAPI HTTP/WebSocket 入口层。`router.py` 聚合子路由挂载到 `/api/v1`；各子目录按业务域拆分，**禁止**在 API 层写持久化或 Agent 执行逻辑（委托 `services/`）。上级：[../_ARCH.md](../_ARCH.md)。

## 根级文件

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包导出 | — |
| `dependencies.py` | 核心 | FastAPI 依赖注入统一入口；含路由器级守卫 `require_safe_path_ids`：任一路径参数在白名单外（含超过 255 位）一律 404，不触达存储 | ✅ |
| `router.py` | 核心 | 全量子路由注册表。主界面加载时调用的 router（清单取自真实前端，见 `tests/startup/first_screen_requests.txt`）注册在表头段，健康探测与就绪闸门之前的请求排在最前：FastAPI 按注册顺序匹配并在首次匹配时构建途经的每个 router 的路由状态，所以首屏只构建这一段，其余 router 由启动预热在首屏之后构建；首屏开始调用新端点时，把它的 router 放进表头段并更新清单，两者由 `tests/startup/test_route_table_order.py` 互相核对 | — |

## 子模块导航（按域）

| 域 | 路径 | 职责 |
|----|------|------|
| Agent 对话 | [agents/](agents/_ARCH.md) · [agents/general_agent/](agents/general_agent/_ARCH.md) | 流式对话、模板、子 Agent、Harness 桥 |
| 审批 | [approvals/](approvals/_ARCH.md) | 全局 HITL Drawer recovery |
| 产物应用 | [artifact_apps/](artifact_apps/_ARCH.md) · [apps/](apps/_ARCH.md) | 已安装 HTML 产物：授权、活动日志、宿主 fetch 代理；`/apps/{id}/manifest.webmanifest` 公开 PWA manifest |
| 聊天/项目 | [chats/](chats/_ARCH.md) · [projects/](projects/_ARCH.md) | 会话 CRUD、项目归属 |
| 看板 | [kanban/](kanban/_ARCH.md) | Board/Task、Specify/Decompose、Pipeline |
| 批量目录 | [batch_directory/](batch_directory/_ARCH.md) | 同一 prompt × N 目录并行批次（创建/聚合/取消/重试/重跑） |
| 技能 | [skills/](skills/_ARCH.md) · [skill_optimization/](skill_optimization/_ARCH.md) | 技能 CRUD、进化、质量、版本与回滚 |
| 插件导入 | [plugins/](plugins/_ARCH.md) | Agent Plugins 1.0.0 preview/confirm |
| 记忆 | [memory/](memory/_ARCH.md) · [memory/operations/](memory/operations/_ARCH.md) | 记忆 CRUD、指挥中心、Shared Context |
| 渠道 | [channels/](channels/_ARCH.md) | Webhook/管理端点（local 模式） |
| 安全 | [security/](security/_ARCH.md) | 仪表盘、Profile、Vault、E-Stop |
| 扩展桥 | [extension/](extension/_ARCH.md) | Chrome MV3 WebSocket + 域名授权 |
| Connect | [connect/](connect/_ARCH.md) | 外部 Agent 连接向导 |
| 集成 | [integrations/](integrations/_ARCH.md) · [credentials/](credentials/_ARCH.md) | MCP/OAuth/本机 Ollama 探测 |
| 供应商状态 | [providers/](providers/_ARCH.md) | LLM Provider 额度与余额健康探针端点 |
| 配置 | [config/](config/_ARCH.md) · [features/](features/_ARCH.md) | Omni-Config、功能开关 |
| 定时/任务 | [cron/](cron/_ARCH.md) · [tasks/](tasks/_ARCH.md) · [background_tasks/](background_tasks/_ARCH.md) | Cron、异步任务、后台 worker |
| 终端 | [terminal/](terminal/_ARCH.md) | 交互终端：会话 REST 与 WebSocket 流，只给本机可信连接（部署无 shell 或远程连接被拒） |
| 会话工作树 | [session_worktrees/](session_worktrees/_ARCH.md) | 每个会话自己的仓库副本（git worktree）：隔离、读改动、提交、删除，以及 setup 设置；推送与 PR 只给本机可信连接 |
| 语音/媒体 | [voice/](voice/_ARCH.md) · [stt/](stt/_ARCH.md) · [tts/](tts/_ARCH.md) · [media/](media/_ARCH.md) | 实时语音、STT/TTS、媒体库 |
| 运维 | [health/](health/_ARCH.md) · [system/](system/_ARCH.md) · [statistics/](statistics/_ARCH.md) · [runs/](runs/_ARCH.md) | 健康检查、关机、统计、聚合运行历史 |
| 浏览器录制 | [browser_recording/](browser_recording/_ARCH.md) | Browser Skill 录制向导 — WebSocket 控制 + Skill 生成 |
| 浏览器会话 | [browser_sessions/](browser_sessions/_ARCH.md) | 已保存浏览器登录会话管理 — 全局保险库的列表/删除、全部保险库的过期清理 |
| 其他 | [wiki/](wiki/_ARCH.md) · [faq/](faq/_ARCH.md) · [eval/](eval/_ARCH.md) · [migration/](migration/_ARCH.md) · [goals/](goals/_ARCH.md) · [memory/follow_ups/](memory/follow_ups/_ARCH.md) · [companion/](companion/_ARCH.md) · [compounding_playbook/](compounding_playbook/_ARCH.md) · [budget/](budget/_ARCH.md) · [risk/](risk/_ARCH.md) · [audit/](audit/_ARCH.md) · [internal/](internal/_ARCH.md) · [instance_archive/](instance_archive/_ARCH.md) · [webui/](webui/_ARCH.md) · [openai_compat/](openai_compat/_ARCH.md) · [mem0_compat/](mem0_compat/_ARCH.md) · [widget_storage/](widget_storage/_ARCH.md) | 各产品子功能 HTTP 薄层 |

## 约束

- 单租户：路由与依赖**无** `user_id` 多租户语义（`tests/architecture/test_no_user_id.py`）。
- SaaS sandbox：认证经 `middleware/auth.py` HMAC；部分端点拉 Control Plane internal API（见 `services/security/`）。
- 渠道 Webhook 动态注册见 `main.py` `init_channel_routes()`，非全部列于 `router.py`。
- **`api/` 与 `services/` 非 1:1 目录镜像**：贡献者域名词对照见根目录 [CONTRIBUTING.md § API ↔ Services domain vocabulary](../../../CONTRIBUTING.md#api--services-domain-vocabulary)；CI 锁见 [tests/architecture/test_api_services_vocabulary.py](../../tests/architecture/test_api_services_vocabulary.py)。
