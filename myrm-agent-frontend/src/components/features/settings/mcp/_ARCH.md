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
| `MCPRegistryBrowser.tsx`     | 注册中心浏览器：搜索（防抖 300ms，不足 3 个字符只列第一页）+ 游标分页（「加载更多」沿用产生该游标的那次搜索，跨页重复条目只留一份，只采用最后一次搜索的结果）；失败时给出「重新加载」，因为注册中心不再接受的游标永远不会再成功，重试必须从第一页重来；已安装的服务器显示「已安装」而不是隐藏                       |
| `MCPRegistryCard.tsx`        | 注册中心服务卡片：图标/名称/描述/发布者/版本/托管或本地运行标记；有可一键安装的方式才给「安装」，否则只给详情链接                                                                      |
| `MCPRegistryIcon.tsx`        | 发布者图标（卡片与向导共用）：不带来源页地址、懒加载；加载失败（404、被拦截）换成占位，按失败的地址记，换一个地址会重新尝试                                                              |
| `MCPInstallWizard.tsx`       | 安装向导外壳：服务器信息、运行方式（托管端点 / 本地命令，多种时可切换，并原样展示将写入的端点或命令行）、第三方未审核提示（本地运行再加一条运行环境提示）、安全扫描说明；选中的方式交给 `MCPInstallOptionForm`，切换方式时表单按 `key` 重置 |
| `MCPInstallOptionForm.tsx`   | 所选方式向用户要的东西：普通输入（默认值预填、有限选项用下拉、必填校验）与凭据清单（只列将存放的密钥名和是否必填，不给输入框）；点安装只交出 `{server, option, values}`，成功后的收尾由调用方的 `useMcpRegistryInstall` 负责 |

## 依赖

- `hooks/settings/useMcpSecurityGate.ts`：`gateMcpEnable` / `gateMcpConfig` / batch 统一门禁
- `hooks/settings/useMCPConfig.ts`：配置状态、保存/启用/导入流程；`persistConfigs` 在变更与 baseline 不同时弹出 reload 确认
- `lib/utils/mcpScanFindingText.ts`：`threat_type` 双语 + verify posture 错误 findings 解析（Editor/Ack/toast/catalog）
- `hooks/settings/useMcpRegistryInstall.ts`：安装收尾（构造配置 → 静态扫描 → 高风险确认 → 添加并提示还需添加的密钥），由 `MCPSection` 持有，向导只负责收集输入
- `services/llm-config.ts`：`/integrations/mcp/scan`、`/integrations/mcp/scan-batch`、`/integrations/mcp/verify`、`/integrations/mcp/oauth/*` API
- `services/mcpRegistry.ts`：`/integrations/mcp/registry/search`（注册中心协议的游标分页搜索；服务端读哪个注册中心由 `MCP_REGISTRY_URL` 决定）
