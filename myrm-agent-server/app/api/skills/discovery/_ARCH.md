# api/skills/discovery/

## 架构概述

技能发现接口域：搜索、安装/预览、更新检查、卸载、镜像探针、URL 分析与自定义来源管理。声明与 schema 收敛于本子包，对外由 `__init__.py` 门面聚合。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 聚合导出 `router` 与全部 schema 名，保持外部 import 稳定 | ✅ |
| `routes.py` | 核心 | `/discovery/*` 读路径：search（含 package_type 过滤与 MCP 声明透传）、recommended（按 `Accept-Language` 返回推荐货架，条目带许可证与安装状态）、preview、detail、updates、registry-probe；并挂载 sources / index_admin / install 子路由 |  |
| `sources.py` | 核心 | 自定义技能来源：列表、探测添加、删除 |  |
| `index_admin.py` | 核心 | 静态索引状态/刷新与技能池同步 |  |
| `install.py` | 核心 | `/discovery/*` 写路径：install/update/uninstall（受沙箱能力门控）、analyze-url、install-from-url；uninstall 支持父子技能级联清理与依赖者校验，安装响应形状只在这里构造 | ✅ |
| `schemas.py` | 契约 | 请求/响应 Pydantic 模型（含 `SkillInstallRequest`、`SkillPreviewResponse`、`CustomSource*`、`SkillPoolSync*`、`StaticIndexStatusResponse`）；响应里带注册表、包或扫描器文字的字段都是 `EncodableStr`（定义在上级 `schemas.py`），孤立代理字符在校验时换成 `U+FFFD`，JSON 响应才编码得了 | ✅ |

## 依赖

- `app.api.skills._deploy_capability` — 落盘本地技能的沙箱能力门控
- `app.core.skills.audit::audit_skill_action` — 技能操作审计
- `myrm_agent_harness.toolkits...market` / `app.core.skills.marketplace` — 搜索与安装编排
