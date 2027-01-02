# com.myrmagent.mobile 测试包架构

[INPUT]
- 被测主源码包与 JUnit4 / kotlinx-coroutines-test / JNA-UniFFI 绑定

[OUTPUT]
- 按域拆分的 JVM 单测子包

[POS]
测试根包；各子包说明见其目录 `_ARCH.md`。

父模块：[../../../../_ARCH.md](../../../../_ARCH.md)

## 子包

| 子包 | 职责 |
|------|------|
| `core/` | 共享向量/配对/重试策略/批量审批/编辑向量、真实后端握手传输恢复、timeout/5xx 读写差异与响应上限测试 |
| `session/` | 加密凭据落盘不泄明文、宿主名册持久化、多宿主切换/撤销隔离、双槽令牌与严格用途、spawn/外部审批/Cron、attach 终止、历史分页/catchup/takeover 快照与中继 landing 测试 |
| `approval/` | 前台 RESUMED 与在途提交门控测试 |
| `ui/` | 只读 HTML 预览文档转义、CSP 与主动内容净化测试 |
| `support/` | Python 互通过程管理、录制传输、测试令牌与 JSON 语义比较辅助 |
