# services 模块架构


---

## 架构概述

业务服务层。协调 Agent、工具和数据库，实现具体业务逻辑。被 API 层调用，调用 ai_agents 和 core 层。
按业务域组织为子模块。

### 桌宠术语（companion vs mascot）

| 名称 | 路径 | 职责 |
|------|------|------|
| **Companion** | `companion/` + `api/companion/` | 桌宠 Observer 反应、进化资格查询（用户可见「伴侣」行为） |
| **Mascot** | `mascot/` | 流式事件到桌宠动画状态的映射（结果写入事件的 `mascot_status` 字段） |

前端桌宠 UI 在 `myrm-agent-frontend/src/components/features/companion/`；桌宠状态由 `messageStream/handleMessageStream.ts` 读取事件的 `mascot_status` 字段更新。

---

## 子模块清单

| 模块 | 地位 | 职责 | 文档 |
|------|------|------|------|
| `agent/` | ✅ 核心 | Agent 相关服务（CRUD、流式执行、搜索、进化引擎） | [_ARCH.md](agent/_ARCH.md) |
| `chat/` | ✅ 核心 | 聊天服务（会话管理、消息处理、压缩、对话召回） | [_ARCH.md](chat/_ARCH.md) |
| `project/` | ✅ 核心 | 项目管理服务（CRUD + 会话归属移动/批量移动） | [_ARCH.md](project/_ARCH.md) |
| `workspace/` | ✅ 辅助 | Project vault 目录变更检测（watchdog→SSE） | [_ARCH.md](workspace/_ARCH.md) |
| `terminal/` | ✅ 核心 | 交互终端（真 PTY）：会话注册表、可分离重连与回滚缓冲、慢客户端被丢弃而不拖住 shell、按用户与总量设上限、启动目录限定在聊天的工作区根、外部 Agent 登录命令；只给本机可信连接开放 | [_ARCH.md](terminal/_ARCH.md) |
| `auth/` | ✅ 核心 | 认证服务（OAuth、本地认证） | [_ARCH.md](auth/_ARCH.md) |
| `config/` | ✅ 核心 | 配置管理服务（CRUD、加密、迁移、健康监控、首次配置） | [_ARCH.md](config/_ARCH.md) |
| `memory/` | ✅ 核心 | 记忆业务服务（备份/恢复、Shared Context 共享上下文治理） | [_ARCH.md](memory/_ARCH.md) |
| `skills/` | ✅ 核心 | 技能相关服务（权限、经验账本、草稿通知、自动提取；按域收敛为 `evolution_review/` 与 `growth/` 两个子包 + 门面） | [_ARCH.md](skills/_ARCH.md) |
| `cron/` | ✅ 辅助 | 定时任务前置验证门禁与先验成功统计服务 | [_ARCH.md](cron/_ARCH.md) |
| `plugins/` | ✅ 核心 | 插件导入编排（Agent Plugins 1.0.0：ZIP 解析包装、staging 会话、预览构建、confirm 落盘 + Agent 绑定） | [_ARCH.md](plugins/_ARCH.md) |
| `skill_optimization/` | ✅ 核心 | Skill 版本服务（版本快照双写、一键回滚、批次撤销快照） | [_ARCH.md](skill_optimization/_ARCH.md) |
| `event/` | ✅ 核心 | 事件记录（Agent 运行时事件持久化 + Turn 生命周期管理） | [_ARCH.md](event/_ARCH.md) |
| `kanban/` | ✅ 核心 | Kanban 看板业务编排（mixin facade + orchestrator 模块 + TaskRunner + diagnostics） | [_ARCH.md](kanban/_ARCH.md) |
| `batch_directory/` | ✅ 核心 | 批量目录并行 Prompt 编排（同一 prompt × N 目录 → Kanban 任务扇出 + 聚合进度 + 终态通知） | [_ARCH.md](batch_directory/_ARCH.md) |
| `budget/` | ✅ 核心 | 预算治理服务（BudgetPolicy 持久化 + DailyBudgetGuard） | [_ARCH.md](budget/_ARCH.md) |
| `connect/` | ✅ 核心 | 外部 Agent 连接管理（Profile 注册、Token 生成/验证/吊销、Doctor 健康检查） | [_ARCH.md](connect/_ARCH.md) |
| `external_agents/` | ✅ 辅助 | 外部 CLI 委托 RuntimePool 按 chat 复用、在途 turn 计数、idle 回收 | [_ARCH.md](external_agents/_ARCH.md) |
| `risk/` | ✅ 核心 | 风险检测服务（规则引擎、常量、检测逻辑） | [_ARCH.md](risk/_ARCH.md) |
| `commerce/` | ✅ 核心 | 高风险外发动作的执行凭证与熔断（收据绑定外发台账行、滑点/回撤熔断判定） | [_ARCH.md](commerce/_ARCH.md) |
| `security/` | ✅ 核心 | 安全配置服务（Profile 管理：CRUD、激活、克隆、内置 profile 种子） | [_ARCH.md](security/_ARCH.md) |
| `features/` | ✅ 核心 | Feature Flags 服务（注册、用户覆盖配置持久化） | [_ARCH.md](features/_ARCH.md) |
| `progression/` | ✅ 辅助 | 用户能力进度服务（里程碑追踪、等级计算、Feature Gate 联动） | — |
| `repair/` | ✅ 核心 | 运行时修复动作契约与白名单执行服务 | [_ARCH.md](repair/_ARCH.md) |
| `system_service/` | ✅ 核心 | 用户级 7×24 常驻服务（macOS LaunchAgent / Linux systemd user）：单元安装启停、固定回环端口与单数据目录、后端获锁绑定后自写自清的服务身份、永久错误止损与聚合主机体检（`myrm service` / `myrm doctor`） | [_ARCH.md](system_service/_ARCH.md) |
| `approvals/` | ✅ 核心 | 审批注册表（Agent 操作审批流） | [_ARCH.md](approvals/_ARCH.md) |
| `channels/` | ✅ 核心 | 渠道业务编排（实例配置、CP egress、配对绑定） | [_ARCH.md](channels/_ARCH.md) |
| `checkpoint/` | ✅ 核心 | 会话检查点业务服务 | [_ARCH.md](checkpoint/_ARCH.md) |
| `companion/` | ✅ 辅助 | 桌宠 Observer 反应与进化状态（见上方术语表） | [_ARCH.md](companion/_ARCH.md) |
| `copilot/` | ✅ 辅助 | Lean Co-Pilot：RunDigest SSOT + Session Advisor（旁路只读问答） | [_ARCH.md](copilot/_ARCH.md) |
| `mascot/` | ✅ 辅助 | 流式事件到桌宠动画状态的映射（见上方术语表） | [_ARCH.md](mascot/_ARCH.md) |
| `context/` | ✅ 核心 | Shared Context / Context Bundle 业务编排 | [_ARCH.md](context/_ARCH.md) |
| `artifacts/` | ✅ 核心 | 产物业务编排与 API 侧用例 | [_ARCH.md](artifacts/_ARCH.md) |
| `artifact_apps/` | ✅ 核心 | 已安装产物应用：安装登记、按能力授权、活动日志、宿主 fetch 代理 | [_ARCH.md](artifact_apps/_ARCH.md) |
| `audit/` | ✅ 辅助 | 审计日志业务服务 | [_ARCH.md](audit/_ARCH.md) |
| `integrations/` | ✅ 核心 | 集成连接编排与用户配置 | [_ARCH.md](integrations/_ARCH.md) |
| `providers/` | ✅ 核心 | 服务提供商与实时余额探测业务服务 | [_ARCH.md](providers/_ARCH.md) |
| `providers/` | ✅ 核心 | LLM 供应商服务（多供应商余额实时探活、并发缓存、Fail-open 本地流水兜底） | [_ARCH.md](providers/_ARCH.md) |
| `webui/` | ✅ 辅助 | WebUI 专用服务（Remote 模式认证、二维码） | [_ARCH.md](webui/_ARCH.md) |
| `system/` | ✅ 辅助 | 系统运维与技术支持排障包聚合服务（Support Debug Bundle） | [_ARCH.md](system/_ARCH.md) |
| `instance_archive/` | ✅ 核心 | 整实例导出/导入与恢复点：路径与表分类策略、口令信封、可续传上传、启动前原子换入与撤销、本地/桌面定时整实例备份（`auto_backup/`；机制在 harness `infra/state_archive/`） | [_ARCH.md](instance_archive/_ARCH.md) |
| `locked_use/` | ✅ 辅助 | Locked Use 协调层（Computer Use 锁屏解锁编排，集成 SleepInhibitor + Tauri IPC） | [_ARCH.md](locked_use/_ARCH.md) |
| `infra/` | ✅ 辅助 | 基础设施维护（沙箱清理、防休眠、系统通知） | [_ARCH.md](infra/_ARCH.md) |
| `background/` | ✅ 辅助 | 后台守护任务 | [_ARCH.md](background/_ARCH.md) |
| `wiki/` | ✅ 辅助 | Wiki 服务（记忆转 Wiki） | [_ARCH.md](wiki/_ARCH.md) |
| `faq/` | ✅ 辅助 | Channel FAQ 语义缓存（per-agent Q&A CRUD + 零 LLM 拦截 + 命中追踪） | [_ARCH.md](faq/_ARCH.md) |
| `migration/` | ✅ 辅助 | 外部助手数据迁移（Wizard 本机可发现 6 源：Hermes/OpenClaw/Claude Code/Codex/Pi/PLUR；ZIP 通道：ChatGPT/gbrain 与 PLUR） | [_ARCH.md](migration/_ARCH.md) |
| `org_model_policy/` | ✅ 辅助 | Org 模型白名单 revision + agent build enforce | [_ARCH.md](org_model_policy/_ARCH.md) |
| `compliance/` | ✅ 辅助 | 公众号草稿推送前合规扫描（HITL draft 专用） | [_ARCH.md](compliance/_ARCH.md) |
| `files/` | ✅ 辅助 | 非 HTTP 文件内容提取（PDF/Office bytes→text） | [_ARCH.md](files/_ARCH.md) |
| `extension/` | ✅ 辅助 | 浏览器扩展桥 WebSocket 生命周期与 CDP 代理 | [_ARCH.md](extension/_ARCH.md) |
| `theme/` | ✅ 辅助 | 主题包 inspect/install/export（`.myrmtheme`） | [_ARCH.md](theme/_ARCH.md) |
| `onboarding/` | ✅ 辅助 | Server 层原子 onboarding 预设编排（agent template + cron blueprint 复用） | [_ARCH.md](onboarding/_ARCH.md) |
| `browser_recording/` | ✅ 辅助 | 浏览器录制会话业务层（session 生命周期、Harness capture 序列化、技能草稿生成） | [_ARCH.md](browser_recording/_ARCH.md) |
| `web_fetch/` | ✅ 辅助 | Web Fetch Escalation Layer（Jina/Firecrawl L4 远程读取 fallback，默认 OFF） | [_ARCH.md](web_fetch/_ARCH.md) |
| `workflow_templates/` | ✅ 辅助 | WorkflowTemplateStore server adapter（与 DW 引擎共享 workflow_events.db） | [_ARCH.md](workflow_templates/_ARCH.md) |
| `hosting/` | ✅ 核心 | Artifact 多目标发布业务层（Vercel/HTTP Webhook、SSRF 防护） | [_ARCH.md](hosting/_ARCH.md) |
| `compounding_playbook/` | ✅ 辅助 | Settings「复利闭环」checklist 聚合服务（memory/skills/cron/verify 就绪状态） | [_ARCH.md](compounding_playbook/_ARCH.md) |
| `sandbox_wake/` | ✅ 辅助 | 云托管沙箱到点唤醒上报（目标额度窗口 / cron 的下一次必须运行时间 → 控制平面 `wake-schedule`） | [_ARCH.md](sandbox_wake/_ARCH.md) |
---

## 依赖关系

### 内部依赖
- `app/ai_agents/`：Agent 配置和工厂
- `app/core/`：核心基础设施（安全、工具、存储）
- `app/database/`：数据模型和会话管理

### 被依赖方
- `app/api/`：HTTP 接口层调用 services 层
- `app/main.py`：生命周期管理（cleanup 启停）

### 与 `api/` 的目录对应

`services/` 子目录名常与 `api/` 不同（如 `agent/` ↔ `agents/`）。完整对照表见根目录 [CONTRIBUTING.md § API ↔ Services domain vocabulary](../../../CONTRIBUTING.md#api--services-domain-vocabulary)；CI 锁见 [tests/architecture/test_api_services_vocabulary.py](../../tests/architecture/test_api_services_vocabulary.py)。
