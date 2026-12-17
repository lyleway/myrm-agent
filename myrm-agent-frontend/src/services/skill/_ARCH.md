# skill/ 模块架构

## 架构概述

`@/services/skill` 分片实现：技能基础 CRUD、打包、发现、治理、桌面录制、进化、优化、迁移、推荐货架。`skill.ts`（根）为 facade re-export。

## 文件清单

| 文件              | 职责                                                                                                                                                                                                                                                                      |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `core.ts`         | `/skills/*` 列表/详情/文件、用户配置、启停、环境变量、本机技能路径；`ScanFinding` DTO                                                                                                                                                                                     |
| `packaging.ts`    | 技能包导出预览（摘要 `review_digest`）、下载（带错误码的 `SkillExportError`）、上传、校验、工作区目录打包                                                                                                                                                                 |
| `discovery.ts`    | `/skills/discovery/*`：搜索、预览、安装、更新、卸载、URL 安装、自定义源、技能池同步；信任与进化锁；远程操作（预览/安装/更新）使用 120 秒请求超时                                                                                                                          |
| `curation.ts`     | `/skills/drafts` 后台评审草稿（`approveSkillDraft` / `rejectSkillDraft`）、`/skills/curator/*` 生命周期/配置/扫描/历史/诊断/修复/合并、`/skills/sync/*` 集体同步、预置技能重置与接受上游                                                                                  |
| `recorder.ts`     | `/skills/desktop-recorder/*`：桌面工作流技能录制会话、事件上报、意图计划分析/编译与发布                                                                                                                                                                                   |
| `growth.ts`       | `/skill-growth/*`：cases（含 `total`）、detail、stats、audit；`/evolution/*` 审批、修订与回滚（`rollbackSkillEvolution`）；草稿类条目的批准按响应的 `materialized` 折算 `apply_status`（写不下记 `FAILED` 并带服务端原因），`__tests__/growth.approveCase.test.ts` 覆盖   |
| `growthWire.ts`   | `/skill-growth/*` 与 `/evolution/*` 的线上契约类型（状态与来源枚举、证据 DTO、REST 响应形状）；`growth.ts` 映射为视图模型并再导出公共类型，facade 不直接导出                                                                                                              |
| `optimization.ts` | `/skill-optimization/*` 版本列表/对比/回滚、skill_manage 批次撤销（`/mutations/{id}/rollback`，静默请求：失败提示由调用方给出，不再叠加全局错误 toast；`__tests__/optimization.rollbackBatch.test.ts` 覆盖路由、`ApiError.data.code` 错误码契约与单次失败只出一个 toast） |
| `migration.ts`    | External assistant skill migration staging 与 review client                                                                                                                                                                                                               |
| `recommended.ts`  | `GET /skills/discovery/recommended`：精选第三方技能货架（简介由服务端按 `Accept-Language` 给出中英文）；条目与搜索结果同形，经同一组 discovery 预览 / 安装接口装机，`useSkillDiscovery.browse` 消费                                                                       |

## 依赖

- `@/lib/api`
- `@/store/skill/types`（core 与 curation 复用技能 DTO）
- `skill/core.ts`（discovery 复用 `ScanFinding`）
- `skill/curation.ts`（growth 复用 `approveSkillDraft` / `rejectSkillDraft`）
- `skill/growthWire.ts`（growth 的线上契约类型）
- `skill/discovery.ts`（recommended 复用 `DiscoverySearchResponse` 类型）
- 父模块 [services/_ARCH.md](../_ARCH.md)
