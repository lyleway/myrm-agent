# cron/blueprints/core/

## 架构概述

蓝图核心：类型定义与纯函数（types.py）同注册/填充逻辑（registry.py）分离，前者不依赖任何蓝图数据。上级：[../_ARCH.md](../_ARCH.md)。

蓝图文案（标题、描述、提示词模板、预检脚本模板）每条都带 `zh` 与 `en` 两个键。注册表按调用方的语言取键：任何写法的中文（`zh`、`zh-CN`、`zh_TW`……）读 `zh`，其余语言与空值读 `en`；界面传裸的 `zh`，Agent 传归一后的 `zh-CN`，两条入口取到同一份文案。判定「是不是中文」只用 harness 的 `is_chinese`，这里不另写一份。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 聚合导出类型与注册表能力 | ✅ |
| `types.py` | 核心 | `CronBlueprint`/`BlueprintSlot` 等 dataclass、`BlueprintFillError`、能力与工具常量、时间→cron 纯函数 | ✅ |
| `registry.py` | 核心 | 拼接内置清单、`get_blueprint`、`fill_blueprint` 与槽位校验；按调用方语言为名称、提示词、预检脚本与 Agent 读的蓝图清单取文案 | ✅ |

## 依赖关系

- `registry.py` → `types.py`
- `registry.py` → harness `utils/locale.py`（`is_chinese`）
