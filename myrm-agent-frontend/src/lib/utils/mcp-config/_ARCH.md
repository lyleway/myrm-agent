# lib/utils/mcp-config/

MCP 配置域子包：transport/keepalive 语义归一化、JSON 配置解析、扫描 finding 文案、服务器身份判重与注册中心安装配置构建。**无** React 组件，全部纯函数。

对外唯一门面为 `index.ts` barrel（`@/lib/utils/mcp-config`）；组件层消费点一律经 barrel 取公开符号，不深路径引用内部构件。

`__tests__/` 覆盖归一化、解析、身份与注册中心安装配置行为。

- `index.ts`：域门面 barrel — 显式导出清单聚合五文件公开符号，组件层统一导入入口；新增导出须同步本清单（漏加即 typecheck 断裂，编译器护栏）。
- `mcpConfigNormalizer.ts`：MCP 配置语义归一化 — transport 规范化（`http` → `streamable_http`）、keepalive 语义清零（`stdio` 无 keepalive）与单条/批量服务配置归一。
- `mcpConfigParser.ts`：MCP 配置解析器 — JSON 文本到 MCPServiceConfig 解析（parseMCPConfigsFromJSON / parseServerConfig），transport/keepalive 经包内 `mcpConfigNormalizer.ts` 归一；结果缓存 TTL/工具白名单保留 camelCase 与 snake_case 两种来源。
- `mcpServerIdentity.ts`：服务器身份 — 显示名对应的工具名 `mcp__{server}__{tool}` 里的 `{server}` 段（`mcpServerIdentity`，仅包内与测试使用）：ASCII 名字折叠后非空且不超过上界 `MAX_MCP_IDENTITY_LENGTH`（49，仅包内与测试使用）则取折叠结果；更长的 ASCII 名字取「折叠结果的可读开头 + 折叠结果的哈希」，所以 `a-b` / `a_b` / `a b` 仍是同一台服务器；其余名字取「折叠结果 + 显示名的 6 位 FNV-1a 哈希」。上界保证任何服务器的前缀 `mcp__{身份}__` 都给 8 位摘要留出位置，工具全名不会超过 64 个字符（OpenAI 文档写明函数名最长 64，Anthropic 为 128）；与后端 `toolkits/mcp/server_identity.py` 同一规则，两侧测试读同一份 `shared/config/mcp_server_identity.json` 向量。身份相同的两台服务器不能并存，所以新增服务器的入口都按身份判重：`findSameMcpServer`（表单校验、目录连接对话框的重复守卫与落库复核、目录卡片的连接状态）、`partitionByMcpIdentity`（JSON 导入，含同批内）、`uniqueMcpName`（注册表安装自动加 `-2`、`-3`）。反方向由 `mcpServerNameResolver` 承担：把工具名里的身份还原成用户起的名字（排在前面的服务器占有身份，与运行时先到先得一致），供工具行、审批标题与被拦下的操作行显示服务器名，而不是 `unnamed_dd4acd`。前端的判定只是提前拦截，后端才是权威：名字里连续超过 30 个组合符时两侧的哈希段不同（Python 先经 Stream-Safe 形式），Python 与 Node 的 Unicode 数据对个别生僻字符的归一结果是否一致没有核对，所以「两侧对同一个名字给出同一个身份」对这两类名字不成立。
- `registryInstall.ts`：注册中心安装配置 — `buildRegistryMcpConfig(detail, values)` 把后端给出的安装方案与用户填的值合成 MCPServiceConfig：`{名称}` 占位符在这里代入（替换函数而不是替换串，密钥里的 `$&`、`$1` 保持原样；占位符名取自不受信的注册中心，只认自有属性，`constructor`、`__proto__` 之类解析不到继承成员），所以密钥不经服务端；引用了留空输入的环境变量或请求头整条丢弃，不发空值；经 `parseServerConfig` 产出，环境变量落在运行时读取的 `extra_params.env`，请求头在配置本身上，并记下 `extra_params.registryQualifiedName` 供「已安装」过滤；配置名为 `<发布者>-<名称>`（名称已含发布者时不重复，只留 `[a-zA-Z0-9_-]`，不超过 50 个字符，不含字母数字时退回 `mcp-server`）。向导用 `initialRegistryValues`（预填默认值）、`missingRegistryInputs`（必填且为空）、`isSecretRegistryInput`（注册中心标了密钥，或名字像 key / secret / token / password / credential / auth 就用密码框）。
- `mcpScanFindingText.ts`：MCP 扫描 finding 文案 — finding 字段/描述/建议/阻断消息格式化与 API 错误详情解析（parseMcpFindingsFromApiErrorDetails）；有译文用译文、没有就显示服务端原文，是否有译文用 `t.has(key)` 判断（next-intl 对缺失的键返回带命名空间的键路径，比较返回值永远不相等）；单测用真实 `createTranslator` 跑中英双语的 `mcpThreat` / `mcpThreatRec`。

## 依赖

- `@/store/config/types`（POS: 配置类型定义）— MCPServiceConfig / MCPScanFinding 类型。
- `@/services/mcpRegistry`（POS: 注册中心客户端）— 仅取 `MCPRegistryServerDetail` / `MCPRegistryInput` 类型，`registryInstall.ts` 不发请求。
- `@shared/config/mcp_server_identity.json`（POS: 名字与期望身份的向量）— 仅 `__tests__/mcpServerIdentity.test.ts` 读取，运行时代码不读。
