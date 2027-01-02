# data 包架构

[INPUT]
- Android `Context`、SharedPreferences、AndroidKeyStore
- 宿主配对链接解析结果（`PairingLinkInfo`）与 `HostProfile`
- 核心 `CredentialStore` 回调接口

[OUTPUT]
- `KeyValueStore` / `CredentialCipher` 抽象与 `EncryptedCredentialStore`（仅写 AES-GCM 密文）
- `AndroidKeystoreCipher`（AndroidKeyStore AES-256-GCM 不可导出 key，`secretKey()` 同步防并发覆盖）
- `InMemoryCredentialStore`（JVM 单测替身）
- `HostRoster` / `HostRecord` / `HostKind` / `StoredProject`：云端 cloud 与自托管 server 默认槽位、可扩展槽位、仅 id/name 项目模型、四通道字符串映射
- `HostTokenVault`：按宿主命名空间分离持久化 `mobile_hub_list` 令牌与按 chatId 缓存的控制令牌（`myrm-mobile-ui:<hostId>:*`），刷新按 claims 路由且不互相覆盖

[POS]
凭据与宿主档案数据层。`EncryptedCredentialStore` 通过 `CredentialStore` 回调接口供核心与 UI 令牌槽读写，核心键 `myrm-mobile-core:<profile_id>:*` 天然按宿主隔离；`AndroidKeystoreCipher` 的密文布局为 `ivLen(1) || iv || ciphertext+tag`，SharedPreferences 里不出现明文凭据。`HostRoster` 不存储、不构造任何宿主机文件系统路径。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `CredentialStoreCore.kt` | `KeyValueStore`、`CredentialCipher`、`EncryptedCredentialStore`、`SharedPreferencesKeyValueStore`、`InMemoryCredentialStore` |
| `AndroidKeystoreCipher.kt` | AndroidKeyStore AES-GCM 加解密与 IV/tag 编解码，同步首次建钥 |
| `HostRoster.kt` | `HostRecord`/`HostKind`/`StoredProject`、`toProfile()`、名册 default/add/select/applyParsedLink/setProjects/markUnpaired/remove 与 JSON 持久化 |
| `HostTokenVault.kt` | Hub/chat 令牌槽持久化、claims 路由、过期判断、刷新更新与清空 |
