# com.myrmagent.mobile 包架构

[INPUT]
- Android `ComponentActivity` 与 `Context`
- `uniffi.myrm_mobile_core` 生成的绑定与 `MobileClient`

[OUTPUT]
- `MainActivity` 与五个功能包的源码组织

[POS]
应用根包。不直接实现协议密码学；只声明 Activity 入口并委托 `ui`、`session`、`core`、`data`、`approval` 包。

父模块：[../../../../../_ARCH.md](../../../../../_ARCH.md)

## 文件清单

| 文件 | 职责 |
|------|------|
| `MainActivity.kt` | Compose 入口与 ViewModel 工厂挂载 |
| `core/` | 传输接口、REST/SSE OkHttp 适配、单飞握手、安全 API 与重试、token 角色、响应上限、SHA-512 公钥指纹 |
| `data/` | 加密凭据存储、AndroidKeyStore cipher、宿主名册与双槽令牌保管库 |
| `session/` | 宿主会话管理、令牌控制器、SSE 流控与移动端点调用 |
| `approval/` | 批量审批草稿/决策、编辑后批准契约与前台审批门控 |
| `ui/` | 五面 Compose UI、ViewModel 与域动作扩展 |
