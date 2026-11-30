# bash/_security/preflight_checks/

## 架构概述

bash 命令执行前的安全检查：每个文件一类检查，`__init__.py` 聚合并保持原有公开函数名。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 聚合导出全部预检函数与共享常量 | ✅ |
| `tool_guard.py` | 核心 | 阻断 bash 中的 myrm_tools（AST/shell 内联脚本/-m/管道/引用脚本）；内联脚本取自 `command_readings`（`bash -lc`、`sh -ec`、`eval`、`trap`、`$(…)` 同样覆盖）；按执行器的路由判定语言（`detect_for_execution`），围栏里的 Python 同样走 AST | ✅ |
| `url_guard.py` | 核心 | URL 数据外泄拦截 | ✅ |
| `destructive.py` | 核心 | 破坏性命令拦截与高风险命令评估：规则表对 `command_readings` 的每一种读法（原文、交给 shell 的每段脚本、其中每条命令单独成文）各判一遍；读不全的命令行拒绝放行 | ✅ |
| `interactive.py` | 核心 | 交互式命令识别 | ✅ |
| `packages.py` | 核心 | 安装包存在性校验 | ✅ |
| `background.py` | 核心 | 未加引号的后台 `&` 检测 | ✅ |

## 依赖关系

- 各模块无横向依赖，全部通过 `__init__.py` 聚合。
- `tool_guard.py` 与 `destructive.py` 读取命令行的方式相同：都用 `toolkits/code_execution/security/shell_command_readings::command_readings`，不各自解析引号。
