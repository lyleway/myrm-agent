# settings/mcp/

## 架构概述

MCP 服务配置 UI 子模块：列表、编辑、JSON 导入、注册中心浏览与安装、安全扫描展示与高风险确认。

## 文件清单

| 文件                         | 职责                                                                                                                                                                                 |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `MCPConfigList.tsx`          | MCP 服务列表、在线状态、OAuth（徽标与授权/断开按钮读取服务端的 `reauth_required`；授权请求带 `server_url`，令牌据此绑定到该服务的源，没有 URL 的配置不发起授权；授权请求的 `redirect_uri` 取自 `mcpOAuthRedirectUri.ts`）、安全 severity 徽章、启用时 verify loading                                                                                                             |
| `MCPConfigEditor.tsx`        | 编辑弹窗、`hostSerial`（state-aware serial mode）开关、`keepaliveInterval` 输入（仅 remote transport 显示，最小 5 秒校验；切换到 `stdio` 自动清空）、结果缓存高级配置（留空/0 关闭；正数 TTL 只缓存下方 allowlist；无隐式 readOnlyHint 自动缓存）、debounce 实时扫描 findings 展示 |
| `MCPArgsPreview.tsx`         | 编辑弹窗里 stdio 命令参数输入框下方的预览：原始输入是 JSON 数组或每行一个，预览成最终传给命令的参数列表；输入为空白时不渲染，JSON 解析失败时显示解析器的原话 |
| `MCPOAuthSection.tsx`        | 编辑弹窗的 OAuth 2.0 分区：Client ID / Secret / 端点 / Scope；顶部只读展示回调地址并带复制按钮，旁注提示在服务商处登记它、换访问来源或端口后要重新登记（客户端渲染后才取页面来源，只在弹窗打开后渲染）                                                              |
| `mcpOAuthRedirectUri.ts`     | `getMcpOAuthRedirectUri`：MCP OAuth 回调地址的唯一来源（`getBackendOrigin()` + 后端回调路由），授权请求与表单展示共用，二者逐字相同；恒为绝对地址，服务端对不是绝对 http(s) 的值返回 422                                                                |
| `MCPHeadersSection.tsx` / `MCPTlsSection.tsx` | 编辑弹窗的自定义请求头分区、TLS / mTLS 分区（仅 HTTP 传输显示）                                                                                                                                                         |
| `MCPDescriptionChoiceDialog.tsx` | 验证后服务器给出的 instructions 与用户填写的描述不同时，二选一的对话框                                                                                                                                                                |
| `MCPJsonImporter.tsx`        | JSON 批量导入弹窗                                                                                                                                                                    |
| `MCPScanAckDialog.tsx`       | 高风险 MCP 配置确认对话框                                                                                                                                                            |
| `MCPReloadConfirmDialog.tsx` | MCP 变更保存前 reload 确认（prompt cache 预期；`useMCPConfig.persistConfigs` 触发）                                                                                                  |
| `DeleteConfirmDialog.tsx`    | 删除确认                                                                                                                                                                             |
| `MCPRegistryBrowser.tsx`     | 注册中心浏览器：搜索框为空时浏览整个注册中心，输入满 3 个字符才发起搜索（防抖 300ms；不足时提示而列表保持不变）；按游标分页「加载更多」；已安装过滤；过期响应丢弃 |
| `MCPRegistryCard.tsx`        | 注册中心服务卡片：图标（发布者托管，不带 referrer、懒加载）/名称/描述/作者/安装按钮；`installable` 为 false 的条目显示「仅支持手动配置」与主页链接，没有安装按钮 |
| `MCPInstallWizard.tsx`       | 安装向导：加载安装方案 → 展示将要运行的命令（stdio）或服务地址（远端）与风险提示 → 填写 `inputs`（密钥与名字像凭据的字段用密码框，有可选值的用下拉框，必填项校验）→ 经 `buildRegistryMcpConfig` 在本地合成配置交给 `onInstall` 并等它完成（期间禁用按钮；失败留在表单里并显示原因）；换一台服务器即整体重置。配置含明文凭据时会被安全扫描拒绝（`MCPSection` 提示被拒字段），向导不写保险库 |

## 依赖

- `hooks/settings/useMcpSecurityGate.ts`：`gateMcpEnable` / `gateMcpConfig` / batch 统一门禁
- `hooks/settings/useMCPConfig.ts`：配置状态、保存/启用/导入流程；`persistConfigs` 在变更与 baseline 不同时弹出 reload 确认
- `lib/utils/mcpScanFindingText.ts`：`threat_type` 双语 + verify posture 错误 findings 解析（Editor/Ack/toast/catalog）
- `services/llm-config.ts`：`/integrations/mcp/scan`、`/integrations/mcp/scan-batch`、`/integrations/mcp/verify`、`/integrations/mcp/oauth/*` API
- `services/mcpRegistry.ts`：`/integrations/mcp/registry/search`、`/integrations/mcp/registry/detail/*`（官方 MCP Registry 经后端代理）
- `lib/utils/mcp-config`（`registryInstall.ts`）：向导的占位符代入、必填校验、密码框判定与配置合成
