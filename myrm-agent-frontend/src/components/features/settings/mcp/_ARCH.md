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
| `MCPRegistryBrowser.tsx`     | 注册中心浏览器：搜索（防抖 300ms）+ 分页加载 + 已安装过滤                                                                                                                            |
| `MCPRegistryCard.tsx`        | 注册中心服务卡片：图标/名称/描述/安装数/作者/安装按钮                                                                                                                                |
| `MCPInstallWizard.tsx`       | 安装向导：详情加载 → 环境变量表单（敏感字段密码框）→ 传输协议检测 → 安全扫描确认                                                                                                     |

## 依赖

- `hooks/settings/useMcpSecurityGate.ts`：`gateMcpEnable` / `gateMcpConfig` / batch 统一门禁
- `hooks/settings/useMCPConfig.ts`：配置状态、保存/启用/导入流程；`persistConfigs` 在变更与 baseline 不同时弹出 reload 确认
- `lib/utils/mcpScanFindingText.ts`：`threat_type` 双语 + verify posture 错误 findings 解析（Editor/Ack/toast/catalog）
- `services/llm-config.ts`：`/integrations/mcp/scan`、`/integrations/mcp/scan-batch`、`/integrations/mcp/verify`、`/integrations/mcp/registry/search`、`/integrations/mcp/registry/detail`、`/integrations/mcp/oauth/*` API
