# bash/_security/

## Overview
bash 执行前安全预检域。

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | 域包入口。 | — |
| `preflight_checks/` | Internal | 安全预检子包：myrm_tools 阻断、URL 外泄、破坏性命令、交互命令、安装包校验、后台 & 检测；`__init__` 聚合原公开函数。详见 [preflight_checks/_ARCH.md](preflight_checks/_ARCH.md) | ✅ |
| `path_guard.py` | Internal | 路径保护预检：凭据路径经 `core.security.path::is_sensitive_file` 判定，读写皆拦；只读证据目录 `evidence/`·`user_inputs/` 与 Goal `protected_paths` 仅拦写，读操作放行，与 `EvidenceReadonlyValidator` 的 `VIEW` 放行同构；写意图按命令名（cp/rm/mv/tee/dd…）、脚本解释器（python/perl/node…）、输出旗标（-o/--output/--output-document）、重定向与就地编辑综合判定；复制/同步类命令（rsync/scp/sftp/smbclient）以末位操作数为目的地，方向确定为写，从而覆盖 `rsync -a dist/ evidence/` 这类目录目标；`tar` 按子命令区分方向（x/r/u 写，c/t 只读）；短旗标可捆绑（`xzf` 等），逐字母扫描，裸操作数（如 `out.tgz`）不参与扫描，`-O`/`--to-stdout` 输出到标准输出视为读；路径操作数同时检查裸词与 `--flag=`/`key=` 后的值，裸词不要求含分隔符，故 `rm -rf evidence` 与 `rm -rf evidence/report.pdf` 同等判定；命令行及其交给 shell 的每段脚本（`sh -c`、`eval`、`$(…)`，由 `command_readings` 给出）逐行经 `core.security.shell_operands::script_operands` 读成 shell 实际交给程序的词：引号与转义已剥，紧贴操作符的重定向目标（`cat<.env`）、花括号（`cat {.env,x}`）与家目录（`~`、`$HOME`）已展开，因此 `cat .e\nv` 与 `cat .e"n"v` 同样命中 `.env`，引号内的 `'{.env,x}'` 是一个字面词；凭据在每个词（含只喂给命令的 heredoc 正文）中查找，不可变规则只在写命令的词中查找；命令过大或嵌套过深、读不完整时拒绝，不按已读部分放行；通配符拼出的名字（`.e?v`）与经 stdin 喂给 shell 的文本，文本守卫读不到，不在此处拦截；带 scheme 的 URI 词跳过；commit message / `echo` 字面量清洗后放行；含反斜杠的词再按原文判一次：Windows shell 把 `\` 当路径分隔符而不是转义，`script_operands` 的 POSIX 读法会把无引号的 `C:\Users\x\.aws\credentials` 读成 `C:Usersx.awscredentials`，词里已没有凭据文件的名字；另保留一条正则兜底裸凭据文件名（分隔符含 `\`）。 | ✅ |

## Key Dependencies

- `../bash_code_execute_tool`（预检接入点）
- `core/security/path`（敏感文件与只读证据规则 SSOT，与 `file_write_tool` 同源；经 `path_guard` 接入）
- `core/security/redact`（`command_preview`：守卫的日志行只显示脱敏并截断后的命令）
- `core/security/shell_operands`（`script_operands`：路径保护读取的词，与工作区白名单读同一份）
- `toolkits/code_execution/security/shell_command_readings`（`command_readings`：命令行及其交给 shell 的脚本；路径保护与 `preflight_checks` 里的破坏性命令、myrm_tools 两个守卫读同一份）
- `agent/middlewares/_session_context`（Goal `protected_paths` 上下文）
- `toolkits/code_execution/`（安全校验）
