# general_agent/factory/

## 架构概述

GeneralAgent 装配包：按执行阶段拆成七个模块，`builder.py` 只保留编排顺序，包根 `__init__.py` 是唯一门面。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出 `build_general_agent` 与内部测试使用的工具/Kanban/回调构造函数 | ✅ |
| `builder.py` | 编排 | 按阶段调用各模块并组装 `AgentRuntimeSpec`，最后调用 `create_skill_agent` | ✅ |
| `llms.py` | 阶段 | 主/回退 LLM；保留独立轻量 LLM 并依次经托管回退、隐私路由与组织模型策略校验，包装器与返回包共用同一个受保护实例 | ✅ |
| `skills.py` | 阶段 | 存储后端、技能后端与运行时技能列表，以及技能状态管理器与多实例技能的默认实例（`resolve_skill_state`；状态管理器起不来只损失实例绑定，不拖垮智能体） | ✅ |
| `mcp_configs.py` | 阶段 | 把会话的 MCP 配置补齐为本次运行实际连接的配置：密钥与 OAuth 经 `prepare_mcp_configs_for_runtime` 补齐（失败只记警告、沿用未补齐的配置），有工作区时挂上超大结果转存回调，再挂上征询回调 | ✅ |
| `runtime.py` | 阶段 | 沙箱执行器、记忆回调/扩展与渠道通知工具 | ✅ |
| `middlewares.py` | 阶段 | 护栏、上下文管线（以主模型为身份，摘要、会话笔记、Wiki 归档由轻量模型承担；交给管线的是隐私包装之前的主模型，隐私包装发生在 harness 构建主模型时，所以 `PrivacyRoutingModel` 不透传模型身份，出现把已隐私包装的模型传给管线 `llm` 的调用方时再重开）、MoA 与 Human-tail 中间件顺序 | ✅ |
| `prompt.py` | 阶段 | 核心提示词与桌面/渠道/会话根目录补充 | ✅ |
| `support.py` | 支撑 | MCP OAuth 注入、Kanban 工具、技能评审与清理回调 | ✅ |

## 依赖关系

- `builder.py` → `llms.py`
- `builder.py` → `mcp_configs.py`
- `builder.py` → `middlewares.py`
- `builder.py` → `prompt.py`
- `builder.py` → `runtime.py`
- `builder.py` → `skills.py`
- `builder.py` → `support.py`
- `middlewares.py` → `runtime.py`
- `middlewares.py` → `support.py`
