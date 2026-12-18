# hooks/settings/

Settings 域状态：系统/个人/MCP 配置与安全门禁。

| 文件                        | 职责                          |
| --------------------------- | ----------------------------- |
| `useSystemConfig.ts`        | 系统配置 load/save/reset      |
| `usePersonalSettings.ts`    | 个人偏好                      |
| `useStoredConfig.ts` | 设置卡片读已存配置的唯一入口：等配置同步管理器知道该键（含「服务端没有这一行」）才给值，读不到则一直不给；卡片只在拿到值后渲染表单，首次编辑不会在默认值上保存并覆盖已存设置 |
| `usePrivacyRoutingSecret.ts` | 本地模型端点密钥：读自独立的加密配置行，与路由偏好分开存取；首次读取等该行同步，用户在此之前已输入的内容不被加载结果覆盖，跟随其它标签页的变更 |
| `useMCPConfig.ts`           | MCP 配置状态、并行连通性验证与保存/启用/删除流程；保存前的名称校验拿其余服务的名字（编辑时不含自己）判重 |
| `mcpConfigHelpers.ts`       | MCP 表单默认值、双语导入模板、参数解析与字段校验纯函数；名称与其它服务共用工具名身份（只差符号或空格也算）即报重名 |
| `useMcpSecurityGate.ts`     | MCP enable/config 安全门禁；`mcpConfigHasSecretRefs` 把 `{{secret:…}}` 请求头与 `required_secrets` 都算作「依赖密钥」，这类配置的连通性验证没有密钥可用，由调用方跳过 |
| `useMcpRegistryInstall.ts`  | 注册中心安装收尾：用所选方式构造配置（名字按身份判重）→ 静态扫描 → 被拒则提示被拒的原因与字段（同手动添加的拒绝文案）、有高风险则挂起等用户确认 → 添加并提示还需在「智能体密钥」添加的密钥（缺必填凭据时配置保持禁用） |
| `useSettingsSubTabUrl.ts`   | Settings 子 tab URL 同步      |
| `useConfigErrorDetector.ts` | 配置错误检测                  |

消费者：`components/features/settings/`。
