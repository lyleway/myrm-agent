# .github/workflows 模块架构

## 架构概述

GitHub Actions 工作流按三层职责治理，由 `myrm-agent-server/tests/architecture/test_ci_workflow_policy.py` 唯一真源机械强检（零未登记文件、零重复门禁、快门禁预算封顶、重套禁挂日常 push/定时空跑、发版 tag 经 `workflow_call` 硬阻断发布）：

### 1. 日常 `push main` + `pull_request` 快门禁（`PUSH_FAST_GATES`，9 份）

只跑极必要、高信噪比、1–4 分钟内出结果且不排队阻塞的检查（除全局公开树守卫外全部强制路径过滤；全部并发按 `github.sha` 或 `cancel-in-progress: true`）：

| 文件 | 触发范围 | 职责 |
|---|---|---|
| `public-tree-guards.yml` | 全局（无路径过滤） | 公开仓红线：私有开发壳引用（`test_no_private_references.py`）、硬编码凭据（`test_no_credential_literals.py`）、遗留/非官方品牌域名（`test_brand_domain_gate.py`）；独立 `--noconftest -c /dev/null`，不装项目依赖 |
| `server-architecture.yml` | server / harness 源码与脚本 / frontend / desktop / extension / shared / CI | 服务端架构与契约快门禁（`run_architecture_gates.sh`：模块可达性差分、分形文档、导入解析、安全配置越权审计、ruff、pyright、Prometheus 规则、含 ORM 归档 schema 对账的 `architecture` 套件）+ `startup-import-gate`（启动导入预算）+ `locked-use-pytest`（Locked Use 回归） |
| `frontend-build.yml` | frontend / extension / shared | `i18n:split`、Vite 生产构建 + SW 打包（`build:sw`）、构建体积门禁、oxlint、strict TS、分形文档、孤儿模块差分、barrel/模块解析、i18n 完整度与高价值运行时契约 vitest（非全量套件） |
| `harness-boundary.yml` | `myrm-agent-harness/**` + `.github/core-platform-matrix.json` | 边界扫描、分形文档、`_ARCH` 清单、导入解析、包根布局与 `-m "architecture and not slow"` |
| `harness-tool-registry.yml` | harness 源码与 server `ai_agents`/`services/agent`/`services/security` + 注册表脚本 | `validate_tool_registry.py`（harness + server 工具注册一致性与文档计数同步） |
| `relay-test.yml` | `myrm-agent-relay/**` + 线协议向量 | 中继 ruff、strict mypy、pytest 与轻量镜像 `/healthz` 冒烟 |
| `mobile-core-ci.yml` | `myrm-mobile-core/**` + E2EE 向量与中间件 | 共享 Rust 协议核格式/clippy/单测（含真实 Python `E2EEMiddleware` 互通）与 UniFFI Swift/Kotlin 绑定校验 |
| `mobile-android-ci.yml` | `myrm-mobile-android/**` + core + design tokens + E2EE | Android 瘦客户端结构门禁、UniFFI Kotlin 绑定、单测（含真实 Python E2EE 互通）、`cargo-ndk` arm64 `.so` 与 Debug APK 校验 |
| `mobile-ios-ci.yml` | `myrm-mobile-ios/**` + core + design tokens + E2EE | iOS 瘦客户端结构门禁、SwiftPM 互通测试、iOS 模拟器静态库与无签名 `xcodebuild` |

### 2. 发版 / PR / 手动全量与重型套件（`RELEASE_HEAVY_SUITES`，10 份）

一律不挂 `push: main`、不挂 `schedule` 定时空跑，统一暴露 `pull_request` + `workflow_dispatch` + `workflow_call`，由发版标签流水线硬阻断调用：

| 文件 | 调用方（tag 发版） | 职责 |
|---|---|---|
| `server-unit-tests.yml` | `desktop-release.yml`（`v*`） | 服务端 4 万+ 全量默认 pytest（`run_default_tests.sh` + `report-failed-tests` 注解） |
| `harness-test.yml` | `desktop-release.yml`（`v*`）、`harness-publish.yml`（`harness-v*`） | Harness 跨平台全量矩阵（Linux 单测含 `ci_stall_guard.py`、Windows TLS/路径/文件锁/ACP/技能归档/computer-use、Linux Xvfb、macOS pasteboard、三平台 real PTY、Chromium 浏览器集成、`fresh-install`、`distribution-packaging-slow`） |
| `docker-smoke.yml` | `desktop-release.yml`（`v*`） | 服务端自托管 Docker 镜像构建与种子/remap 冒烟 + 前端静态 SPA `docker compose` `/sw.js` 冒烟 |
| `desktop-contracts.yml` | `desktop-release.yml`（`v*`） | 桌面发版契约 `tests/architecture/test_desktop_*.py` 与 `test_ci_workflow_policy.py` |
| `desktop-fractal-docs.yml` | `desktop-release.yml`（`v*`） | 桌面分形文档、shell/PowerShell 发版脚本语法、Launch Contract 与 Linux/Windows `cargo check` |
| `install-smoke.yml` | `desktop-release.yml`（`v*`） | `scripts/install.sh`（及手动 Windows `install.ps1`）后端装机冒烟 |
| `harness-cli-contract.yml` | `harness-publish.yml`（`harness-v*`） | 真实第三方 CLI（claude/codex/gemini/qwen/kimi/opencode/pi）参数/握手/审批/终端登录/最低版本/托管安装契约（含 `harness-cli-floor.yml`） |
| `harness-performance.yml` | `harness-publish.yml`（`harness-v*`） | 启动惰性导入集合回归（发版/手动/PR）与 PR 基准阈值测试 |
| `harness-framework-canary.yml` | PR / 手动 | LangChain / LangGraph 声明版本区间上下限金丝雀校验 |
| `recommended-skills-pins.yml` | PR / 手动 | Discover 推荐技能清单外部仓库 pin 真实安装与扫描校验 |

### 3. 发版编排与运维（`RELEASE_AND_OPS`，4 份）

- `desktop-release.yml`（`v*` tag + `workflow_dispatch`）：三平台桌面端构建（macOS Apple Silicon `macos-15`、Windows、Linux AppImage）与 OTA `latest.json` 发布；tag 发布前 `publish-release` 经 `workflow_call` 硬等待 6 项重型门禁（`server-unit-tests`、`harness-tests`、`desktop-contracts`、`desktop-fractal-docs`、`docker-smoke`、`install-smoke`）全绿。非 tag 的 `workflow_dispatch` 仅构建与烟测，不发布 Release。
- `harness-publish.yml`（`harness-v*` tag + `workflow_dispatch`）：双 wheel（release wheel + 多平台 Nuitka core wheel）构建与 PyPI OIDC 发布；tag 上传前 `validate-wheels` 硬等待 `harness-test.yml`、`harness-cli-contract.yml` 与 `harness-performance.yml` 全绿。
- `desktop-release-repair.yml`（`workflow_dispatch`）：桌面发布清单人工修复与补验。
- `harness-cli-floor.yml`（`workflow_call`）：被 `harness-cli-contract.yml` 复用的多 CLI 最低支持版本矩阵。

官网部署在 `myrm-agent-brand` 打 `website-v*` tag，不在本仓。WebUI E2E 走 MCP chrome-devtools，禁止 `@playwright/test` CI 流水线。

## 约束

- 所有 `.github/workflows/*.{yml,yaml}` 必须显式归类并满足 `myrm-agent-server/tests/architecture/test_ci_workflow_policy.py` 的双向红线（快门禁路径/超时/禁重命令/零重复；重套禁 `push main` 与 `schedule`；发版 tag `needs:` 硬阻断）
- `harness-v*` 与桌面发布 `v*` tag 命名空间互不重叠；发布不使用长期 PyPI token
- 架构测试标记 `architecture`：server 的 `tests/architecture/` 由 `conftest.py` 自动标记（`test_gate_membership.py` 守卫例外项）；harness 的 `tests/architecture/` 由 `tests/conftest.py` 自动标记（`test_architecture_marker.py` 守卫）
- 读整棵文件树的公开仓红线守卫留在无路径过滤的 `public-tree-guards.yml`，独立 `--noconftest -c /dev/null` 运行
- 第三方 action 一律钉 40 位 commit SHA 并在行尾注释对应的 tag（`dtolnay/rust-toolchain` 钉 `stable` 分支头，注释 `stable`）；SHA 必须由 `git ls-remote --tags <仓库> refs/tags/<tag> refs/tags/<tag>^{}` 解出（`stable` 用 `git ls-remote <仓库> refs/heads/stable`），禁止手写或凭记忆填写

## 依赖

- 父模块 [../_ARCH.md](../_ARCH.md)
