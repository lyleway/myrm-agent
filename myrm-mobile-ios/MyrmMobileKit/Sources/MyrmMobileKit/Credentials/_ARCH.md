# Credentials 模块架构

[INPUT]
- UniFFI `CredentialStore` 回调接口；Apple Security Keychain API

[OUTPUT]
- `CredentialBackend`、`MemoryCredentialStore`、`NamespacedCredentialStore`、`KeychainAccessibility`、`KeychainClient`、`SecItemKeychainClient`、`KeychainCredentialStore`

[POS]
凭据存储适配层。Rust 键形如 `myrm-mobile-core:<profile_id>:<field>`；宿主再叠加每宿主命名空间前缀，Keychain 使用通用密码与 `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` 供扩展安全读取。

父模块：[../_ARCH.md](../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `CredentialStore.swift` | `CredentialBackend` 契约；线程安全内存实现（测试/预览）；按命名空间前缀隔离的 `CredentialStore` 包装 |
| `KeychainCredentialStore.swift` | `KeychainClient` 可注入契约与 `SecItem` 实现（数据保护钥匙串、更新/新增/删除）；`KeychainCredentialStore` 映射 service/account/accessibility，默认服务 `com.myrmagent.mobile.credentials` |

## 约束

- 禁止在日志中输出键值；读取失败返回 nil，不抛出/不打印密钥。
- 测试使用 `KeychainClient` 替身，不触碰真实钥匙串。
