# session 测试包架构

[INPUT]
- `EncryptedCredentialStore`、`HostRoster`、`HostSessionManager`、真实 `MobileClient`
- `support/InteropServer` 真实配对桌面公钥

[OUTPUT]
- `HostSessionAndCredentialsTest.kt`：XOR 替身 cipher 证明密文存储无明文、损坏密文返回 null；`HostRoster` 默认 cloud/server、自定义槽位、链接落地、项目模型持久化；真实多宿主配对/切换/撤销，验证凭据命名空间隔离、旧会话审批与聊天/SSE 状态清空

[POS]
数据与会话编排域单测。

父模块：[../_ARCH.md](../_ARCH.md)
