# Support 模块架构

[INPUT]
- Foundation/Darwin `Process`、`URLSession` 与 `MyrmMobileKit` 传输契约

[OUTPUT]
- `RecordingTransport`/`FailOnceTransport`/`FailingTransport`、`PythonInteropServer`、`TestFixtures`

[POS]
测试专用支撑代码：记录传输调用以断言单飞/保密/重试边界，启动真实 Python E2EE 服务并生成合成审批与配对夹具。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `RecordingTransport.swift` | 包装任意 `HTTPTransport` 记录请求/响应、请求/响应体、SSE 流状态；统计握手次数与并发峰值；`FailOnceTransport` 定向首次失败验证读写重试；`FailingTransport` 离线计数 |
| `PythonInteropServer.swift` | 定位仓库、服务器 checkout 与 Python 解释器；挑选空闲回环端口、创建临时数据目录、启动 `e2ee_interop_server.py`、读取 `READY <公钥>`、健康检查与停止清理；构造测试配对令牌/链接 |
| `TestFixtures.swift` | 生成 `.example` 配对链接、32 字节测试公钥、配对令牌与双条目批量审批 SSE 事件 |

## 约束

- 测试替身不实现协议逻辑；真实加密/解密仍走 Rust 与 Python 生产代码。
- 不在夹具中写入真实密钥或外部域名。
