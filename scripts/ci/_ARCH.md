# scripts/ci 模块架构

## 架构概述

OSS 仓库 CI 辅助脚本（非运行时）。

## 文件清单

| 文件 | 职责 |
|------|------|
| `install-pre-push-hook.sh` | 安装 git pre-push 钩子，本地推送前跑架构守门 |
| `check_mobile_design_tokens.py` | 跨端品牌视觉真源校验器（`design_tokens.json` ↔ Web CSS 与 Swift/Kotlin `MyrmTheme` 字节级对账） |
| `check_mobile_ui_purity.py` | 一级 UI ToC 净度、原生 emoji、双语键 1:1 校验与共享门禁脚本 400 行天花板守卫 |
| `test_check_mobile_design_tokens.py` | 跨端视觉真源与 UI 净度门禁单测（覆盖一致通过、色值漂移、缺键、emoji/术语拦截与白名单、双语漏键、400 行上限） |
| `desktop-release/` | 桌面发版 CI 脚本 · [desktop-release/_ARCH.md](desktop-release/_ARCH.md) |

## 依赖

- 父模块 [scripts/_ARCH.md](../_ARCH.md)
- Server CI：`myrm-agent-server/scripts/ci/lib_harness_deps.sh`、`run_architecture_gates.sh`、`run_default_tests.sh`
