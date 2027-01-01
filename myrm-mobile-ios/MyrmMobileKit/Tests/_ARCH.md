# Tests 模块架构

[INPUT]
- `MyrmMobileKit` 公共/可测试接口与真实 Python E2EE 互通服务

[OUTPUT]
- `MyrmMobileKitTests` XCTest 目标

[POS]
SwiftPM 测试根，包含单元测试与跨语言回环测试；Support 目录承载测试替身与 Python 服务进程工具。

父模块：[../_ARCH.md](../_ARCH.md)

## 子目录

| 目录 | 职责 |
|------|------|
| `MyrmMobileKitTests/` | 凭据、通知、审批、宿主注册表单元测试与 Python 互通测试 |
