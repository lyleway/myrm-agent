# shared/config/ 模块架构

## 架构概述

前后端共享的静态 JSON 配置。

## Normalize Contract

Legacy storage id remap 在前后端使用**同一算法**（与 [`providers.py`](../../myrm-agent-server/app/services/agent/params/model_config/providers.py) · [`providerIdentityMigration.ts`](../../myrm-agent-frontend/src/store/config/providerIdentityMigration.ts) 一致）：

1. `trim()` 首尾空白
2. `-` → `_`
3. `lower()` 小写
4. 查 `provider_legacy_remap.json`；未命中则返回 trim 后的原 id（不改大小写）

## 文件清单

| 文件 | 职责 | 消费者 |
|------|------|--------|
| `provider_legacy_remap.json` | 遗留 providerId → canonical storage id | `providers.py` · `providerIdentityMigration.ts` · Docker `/shared` · PyInstaller bundle · vitest · pytest |
| `kanban_move_guard.json` | 看板任务手动 move 的流转表：每个起点状态（含「原地不动」）服务端接受的目标状态 | [`kanban-transitions.ts`](../../myrm-agent-frontend/src/components/features/kanban/kanban-transitions.ts) 据此在发起前拦下必败的移动 · 服务端只在测试里读它，运行时不读 |
| `kanban_blocked_reasons.json` | 服务端自己拥有的看板任务阻塞原因（依赖合并失败、模型用量上限、批次暂停、工作目录过宽、运行停在审批请求上、运行停在只能由本人批准的审批请求上、运行停在浏览器要人的一步、外部 Agent 的运行因权限请求无人应答 / 需要登录 / 在这台机器上不可用 / 被安全策略拒绝而停下）的原文，按 key 命名 | [`kanbanBlockedReason.ts`](../../myrm-agent-frontend/src/lib/kanban/kanbanBlockedReason.ts) 按整句匹配译成界面语言 · 服务端只在测试里读它，运行时不读 |
| `mcp_server_identity.json` | MCP 服务器显示名与它在工具名 `mcp__{server}__{tool}` 里的身份段：名字全是 ASCII 且折叠结果不超过 49 个字符的取折叠结果（与旧规则逐字相同），更长的 ASCII 名字取可读开头加折叠结果的哈希，其余加 6 位 FNV-1a 哈希后缀；含常见的中日韩名字、emoji、NFC 两种写法、纯分隔符名字、孤立代理项，以及 49/50/60 个字符的长名字、折叠后才越界的多种写法与刚好越过上界的混合名字 | [`test_server_identity.py`](../../myrm-agent-harness/tests/toolkits/mcp/test_server_identity.py) · [`mcpServerIdentity.test.ts`](../../myrm-agent-frontend/src/lib/utils/mcp-config/__tests__/mcpServerIdentity.test.ts) · 运行时不读 |
| `media_generation_contract.json` | 生成媒体的结果形状与登记规则：图像模型清单、三个媒体工具的返回形状、聊天登记的条目形状，以及两端共同遵守的登记用例 | [`mediaGenerated.ts`](../../myrm-agent-frontend/src/lib/chat/mediaGenerated.ts) · [`imageModels.ts`](../../myrm-agent-frontend/src/lib/utils/media/imageModels.ts) · `ImageTaskCard` / `VideoTaskCard` 的结果解析 · 服务端 [`media_generated.py`](../../myrm-agent-server/app/services/agent/streaming_support/media_generated.py) 实现同一套登记规则，服务端只在测试里读这份文件，运行时不读 |
| `chat_input_limits.json` | 用户在聊天里输入的文字，服务端允许的最大长度（按字符计）：`history_search_query`（侧栏会话搜索、Cmd+K 消息搜索、`@chat:` 选择器、共享上下文历史搜索共用）、`compact_focus_topic`（压缩上下文的聚焦主题）与 `advisor_question`（向会话顾问提的问题） | [`chat-history-search.ts`](../../myrm-agent-frontend/src/lib/constants/chat-history-search.ts) · [`compact-focus-topic.ts`](../../myrm-agent-frontend/src/lib/constants/compact-focus-topic.ts) · [`advisor-question.ts`](../../myrm-agent-frontend/src/lib/constants/advisor-question.ts) 据此给输入框限长、截断发出的文本 · 服务端只在测试里读它，运行时不读 |
| `agent_request_quote.json` | 划词引用在 agent-stream 请求里的线上形状：用户从前面某条消息选中的一段文字，在请求体里就是字符串字段 `quote`。`passages` 是前端原样发出、服务端原样交给回合的示例段落（含换行与制表符、Markdown 与 HTML 字符、引号、emoji、罕见汉字与组合字符），`rejected_shapes` 是服务端必须拒绝（HTTP 422）的其他形状（带 `source_message_id` 与 `quoted_text` 的对象、列表、数字） | [`messageRequest.quote.test.ts`](../../myrm-agent-frontend/src/store/chat/__tests__/messageRequest.quote.test.ts)（真实发送管线，只换掉网络）· 服务端 [`test_quote_request_contract.py`](../../myrm-agent-server/tests/api/agents/general_agent/test_quote_request_contract.py)（真实路由与请求模型，再到智能体的运行时上下文）· [`test_converter_quote.py`](../../myrm-agent-server/tests/services/agent/params/test_converter_quote.py)（请求到智能体参数）；运行时不读 |
| `e2ee_noise_vectors.json` | 远程访问 E2EE 的两端共同遵守的字节：官方 cacophony 的 `Noise_NK_25519_ChaChaPoly_SHA256` 握手向量（逐条消息与握手哈希），以及由服务端实现生成的两个方向的传输密钥与 7 个传输帧（含大于 2^32 与 2^53 − 1 的计数器、小写方法名、非 ASCII 路径） | [`test_noise_nk.py`](../../myrm-agent-server/tests/remote_access/test_noise_nk.py) · [`test_e2ee_frames.py`](../../myrm-agent-server/tests/remote_access/test_e2ee_frames.py) · 前端 [`noise.test.ts`](../../myrm-agent-frontend/src/lib/e2ee/__tests__/noise.test.ts) · [`frames.test.ts`](../../myrm-agent-frontend/src/lib/e2ee/__tests__/frames.test.ts)（经 `e2eeVectors.ts` 读取）；运行时不读 |
| `relay_wire_vectors.json` | 自托管中继的线上格式：子协议名与常量（块大小、窗口、控制载荷上限）、8 个帧（OPEN/DATA/END/HEAD/RESET/CREDIT 各一，含非 ASCII 头与最大 stream id）的十六进制字节及其 JSON 内容，以及 10 条必须被拒绝的畸形输入（过短、未知类别、非 JSON、缺字段、状态码越界或为布尔、额度长度错） | [`test_protocol.py`](../../myrm-agent-relay/tests/test_protocol.py)（中继）· [`test_relay_wire_vectors.py`](../../myrm-agent-server/tests/remote_access/test_relay_wire_vectors.py)（桌面连接器，只验它实现的方向）；运行时不读 |
| `approval_edit_vectors.json` | 审批卡「编辑后批准」两端共同遵守的用例：每条含真实原入参 `original`、卡上的展示形态 `shown`（等于 `redact_for_display(original)`）、改动的字段文本 `edits`、卡片应回传的整份入参 `payload`（不回传时为 null）与应报无效的字段 `invalid`、服务端还原后实际运行的入参 `final`；覆盖数字形态的字符串、2^53 以上的整数、`null`、含换行的值、嵌套对象与列表里的遮蔽令牌、列表元素的对调与以副本覆盖、删一项再追加一项、短凭据下原地改一项、第 9 个键起的入参与写成非法 JSON 的改动 | [`test_edit_args.py`](../../myrm-agent-harness/tests/agent/middlewares/approval/test_edit_args.py)（用 `original`、`payload` 校验 `final`，并断言 `shown` 等于真实展示形态与真实审批载荷）· 前端 [`editedArgs.test.ts`](../../myrm-agent-frontend/src/lib/approval/__tests__/editedArgs.test.ts)（用 `shown`、`edits` 校验 `payload` 与 `invalid`）· [`SingleApprovalCard.editArgs.test.tsx`](../../myrm-agent-frontend/src/components/features/chat-window/__tests__/SingleApprovalCard.editArgs.test.tsx)（把全部用例敲进真实卡片）；运行时不读 |
| `react-preview-modules.json` | React 离线预览的同源白名单模块（含统一 `radix-ui` 包）、`cn` 别名映射与 `@radix-ui/react-*` → 统一 `radix-ui` 命名空间映射 | [`reactPreviewConstants.ts`](../../myrm-agent-frontend/src/components/features/artifacts/constants/reactPreviewConstants.ts)（前端编译门禁）· [`runtime-entry.ts`](../../myrm-agent-frontend/scripts/preview-runtime/runtime-entry.ts)（本地运行时构建） |
| `goal_controls.json` | 目标控制（暂停、恢复、取消、批准、驳回、等待、结束等待）各自能从哪些状态发起、会把目标带到哪个状态，以及目标写操作（状态、预算、子目标）被拒绝时 `detail.code` 的三个取值（目标状态已变、上一回合还在收尾、目标不存在） | [`goalControls.ts`](../../myrm-agent-frontend/src/store/chat/goals/goalControls.ts) 据此决定卡片给出哪些按钮、并认出服务端的拒绝 · 服务端 [`test_goal_controls_contract.py`](../../myrm-agent-server/tests/api/goals/test_goal_controls_contract.py) 把每个「控制 × 状态」打到真实路由核对；服务端只在测试里读它，运行时不读 |
| `design_tokens.json` | 全端唯一品牌视觉真源：从 `theme-variables.css` 与 `tailwind-theme.css` 提取的亮/暗双色板、固定品牌渐变起止色与圆角阶梯（`8/12/16/24`） | [`check_mobile_design_tokens.py`](../../scripts/ci/check_mobile_design_tokens.py) · iOS `MyrmTheme.swift` 与 Android `MyrmTheme.kt` 编译期常量经 CI 字节级对账；客户端运行时不读 |

## Kanban Blocked Reasons Contract

阻塞原因在服务端是一句英文（频道命令、诊断、活动流原样展示），看板卡片与抽屉按整句匹配成界面语言的文案，匹配不上就原样显示，
所以两边的句子必须逐字相同。`kanban_blocked_reasons.json` 是 `{key: 句子}`，key 同时是前端 `kanban.blockedReason.<key>` 的文案 key；
[`test_blocked_reason_contract.py`](../../myrm-agent-server/tests/services/kanban/test_blocked_reason_contract.py)
要求它与服务端常量完全一致。服务端新增、改动阻塞原因句子，或这张表有改动，都要让该测试保持通过，并在前端补上对应文案
（前端按这张表的 key 取文案，缺文案由前端测试拦下）。
服务端自己编的任务结局通知（IM 渠道与 WebUI 聊天）也把这些句子说成任务的语言：
`core/channel_bridge/blocked_reason_text.py` 把表里会进通知的十句（用量上限等待自动恢复、不发通知；批次暂停是标记，批次任务没有聊天目标）
换成 `locales/*.ftl` 的 `blocked_reason_*` 译文，表里新增会进通知的句子而目录没有译文时，
[`test_blocked_reason_text.py`](../../myrm-agent-server/tests/core/channel_bridge/test_blocked_reason_text.py) 失败。

这张表只收服务端自己拥有的原因；`batchPause` 的原文 `batch_pause` 是服务端筛选冻结任务用的标记，值不能改，所以由前端译成可读文案。
其余原因的集合是开放的——目标模式的暂停原因、预算耗尽（含轮数）、智能体自己写的原因——不在表里，界面原样显示。

## Kanban Move Guard Contract

`kanban_move_guard.json` 是 `{起点状态: [可达目标状态]}`，覆盖全部 9 个状态。服务端规则仍在
[`move_orchestrator.move_task`](../../myrm-agent-server/app/services/kanban/move_orchestrator.py)；
[`test_move_guard_contract.py`](../../myrm-agent-server/tests/api/kanban/test_move_guard_contract.py)
把 9 × 9 对状态逐对打到真实的 `POST /kanban/tasks/{id}/move`，接受与否必须和这张表完全一致。
改服务端守卫或这张表，都要让该测试保持通过。

## MCP Server Identity Contract

服务器身份是工具名 `mcp__{server}__{tool}` 里的 `{server}` 段。登记表、审批查询、卸载驱逐、「始终允许」规则与逐工具权限规则都以带前缀的工具名为键，所以两台服务器不能共用一个身份。
规则写了两遍：后端 [`server_identity.py`](../../myrm-agent-harness/src/myrm_agent_harness/toolkits/mcp/server_identity.py)（汇合点、组织服务器合并与插件导入据此判重），
前端 [`mcpServerIdentity.ts`](../../myrm-agent-frontend/src/lib/utils/mcp-config/mcpServerIdentity.ts)（表单、JSON 导入与注册表安装据此判重）。两边对同一个名字必须给出同一个身份，
否则表单放行的名字会在运行时被跳过。

`mcp_server_identity.json` 是 `[{name, identity}]`：harness 测试与前端 vitest 各读一遍，逐条要求实现对 `name` 的结果等于 `identity`。改任一端的规则或这份文件，都要让两条测试保持通过。

## Media Generation Contract

媒体工具的结果由服务端产出、由前端卡片消费，聊天里的卡片又由工具结果登记出来，三处必须对同一份形状达成一致，所以形状写在 `media_generation_contract.json`：

- `image_models`：图像模型清单，顺序与 harness `BUILTIN_PROFILES` 一致；设置页的 `IMAGE_MODEL_OPTIONS` 逐项等于它。
- `shapes`：`generate_result`（`tasks[{task_id, task_type, status}]`）、`image_result`（`images[{url, mime_type}]`、`model`、`prompt`、`latency_ms`，`provider` 可选）、
  `video_result`（`video_urls`）、`speech_result`（`audio_url`、`model`、`duration_seconds` 可选）、登记条目 `task_entry` / `stored_entry`。
  三种结果形状另有两个可选字段：`workspace_files`（工作区里的副本路径，相对工作区根、形如 `./_generated/<id>.<扩展名>`，非空字符串列表）与 `workspace_files_error`（哪些副本没复制成功及原因）；
  异步任务的结果里它们在 `result` 对象内，同步编辑与语音在结果顶层。前端不读这两个字段，登记与卡片都不受它们影响。
  图像、视频、语音地址一律是 `media://<id>`；字段类型只有 `string`（非空）、`number`、`media_reference`、`{list}` 和 `{one_of}`。
- `collector_cases`：工具名 + 结果 + 应登记的条目。服务端 `collect_media_generated` 与前端 `mediaGeneratedEntriesOf` 都逐条跑它。

[`test_media_generation_contract.py`](../../myrm-agent-server/tests/unit/ai_agents/media_tools/test_media_generation_contract.py)
把真实的生成入口、任务执行器、同步编辑、语音工具的输出逐一按 `shapes` 校验，真实的工作区复制器给结果加上的字段必须是形状里声明过的，并跑 `collector_cases`；
前端 [`mediaGenerationContract.test.ts`](../../myrm-agent-frontend/src/lib/chat/__tests__/mediaGenerationContract.test.ts) 与
[`mediaGenerationContract.test.tsx`](../../myrm-agent-frontend/src/components/features/task-card/__tests__/mediaGenerationContract.test.tsx)
用同一份文件核对登记结果、模型清单和两张任务卡片。改任一端的字段名或这份文件，都要让两条测试保持通过。

## Chat Input Limits Contract

服务端对几处用户输入设了长度上限，超过一律 HTTP 422，上限写在各自的请求模型里（`Query(max_length=…)` / `Field(max_length=…)`）。前端不知道上限，用户就会一路敲到提交才失败，
所以数字写在 `chat_input_limits.json`，输入框的限长与发出前的截断都读它。
[`test_chat_input_limits_contract.py`](../../myrm-agent-server/tests/api/chats/test_chat_input_limits_contract.py)
把每个输入逐条打到真实路由：恰好等于上限的文本不能因长度被拒，多一个字符必须是 422，JSON 里的每个上限也都得有路由对应。

上限按字符计（生僻汉字、emoji 算一个字符），浏览器的 `maxlength` 按 UTF-16 单位计，所以输入框只会更早停下，不会放行服务端拒收的文本；
发出前的截断走 [`firstChars`](../../myrm-agent-frontend/src/lib/utils/firstChars.ts)，口径与服务端一致。改服务端上限或这份文件，都要让该测试保持通过。

## Agent Request Quote Contract

用户在消息里选中一段文字点「引用」，这段文字作为一次性上下文随下一条消息发给模型。它在请求体里只有一种写法：字符串字段 `quote`，值就是选中的那段文字，
服务端请求模型（`AgentRequest.quote: str | None`）、智能体参数、`GeneralAgent` 的入参与内核 `<quoted_context>` 注入都是这一个字符串；来源消息号不在请求里，服务端不知道它。
前端的暂存槽 `useQuoteStore` 也只存这段文字，请求开始前由 `sendMessage` 取走一次，每次网络重试带同一段，只回答卡片的 resume 与发送前被拦下的发送不取走；消息没送到智能体（busy、被拒、网络失败）时放回暂存槽，让用户再发一次时仍带着它。

前后端各写一份类型、各测各的，形状就会悄悄分叉：前端写成对象、服务端只收字符串时，每条带引用的发送都在请求模型这一层被 422 拒绝，而两边的测试各自成立。
所以把形状写成数据：`agent_request_quote.json` 的 `passages` 由前端测试经真实发送管线逐条发出并断言 `quote` 就是该段落本身，服务端测试逐条核对每一跳文字都没变：真实路由与请求模型、`convert_to_general_agent_params`、`AgentFactory` 到 `GeneralAgent`
运行时上下文里的 `QuoteAttachment`；`rejected_shapes` 里的每种形状服务端都必须拒绝。
改请求里的引用形状，两端的代码与这份文件要一起改，并让上表里的三个测试保持通过。

## E2EE Noise Vectors Contract

远程访问的端到端加密写了两遍：服务端 [`app/remote_access/e2ee`](../../myrm-agent-server/app/remote_access/e2ee/_ARCH.md) 是桌面一侧（响应方），
前端 [`src/lib/e2ee`](../../myrm-agent-frontend/src/lib/e2ee/_ARCH.md) 是手机一侧（发起方）。两边没有共享代码，字节对不上握手就不会成功，所以把对不对的标准写成数据：

- `handshake`：官方 cacophony 测试向量（`source` 注明出处）。两端各自从给定的临时密钥与静态密钥出发，必须逐条复现全部 6 条消息与握手哈希，说明两份实现都是标准的 Noise NK，而不是只彼此相容。
- `transport`：握手之后两个方向的传输密钥，与服务端实现按这两把密钥生成的 7 个帧（类别、方法、路径、计数器、明文、帧文本）。两端都必须能打开每一帧，并从同样的输入逐字节重新封出同一帧，覆盖关联数据的每一段与 JSON 能精确表示的两端边界（计数器 2^32 + 5 与 2^53 − 1）。

改握手、帧格式或关联数据，两端的代码与这份文件要一起改，并让上表里的四个测试保持通过。

## Approval Edit Vectors Contract

编辑后批准的回传由两端各做一半：前端卡片把用户改过的字段文本合回整份入参发回，harness 的 [`restore_untouched_args`](../../myrm-agent-harness/src/myrm_agent_harness/agent/middlewares/approval/_edit_args.py) 再把没改的部分取回调用本来的值（凭据遮蔽与不可见字符转义都不可逆）。任一半偏了，用户没改的参数就会变，所以把对不对的标准写成数据：

- `original` 是模型要调用的真实入参，`shown` 是卡上显示的形态（遮蔽、转义之后）；harness 测试断言它等于真实的 `redact_for_display(original)`，也等于真实审批载荷里的入参。
- `payload` 是用户按 `edits` 改过之后卡片应回传的整份入参：没改的键取 `shown` 里的值，数字原值仍是数字，字符串仍是字符串；`null` 表示不发编辑（没改动，或有字段无效被卡片拒绝）。
- `final` 是服务端还原后真正运行的入参：只在用户改过的键上与 `original` 不同；浏览器取整后的 2^53 以上整数仍还原成原值，嵌套对象与等长列表里没改的遮蔽令牌也取原值；列表元素对调、被副本覆盖或因前一项被删而上移后，每个元素仍带着自己的凭据（卡上把两处凭据显示得一样时也如此）；被改得与另一项整段一样的元素读作它的副本；其余被改过的元素逐键与卡上它所在位置的展示比对：与展示相同的键取原值，不同的保持所填，该位置若已被挪来的元素占用则整项保持所填，所以复制到别处再改的元素只有在该位置未被占用、且卡上两处凭据显示得一样时才带所在位置的凭据，其余保持所填的遮蔽形态（这些格不在向量文件里，读法见 [`_edit_args.py`](../../myrm-agent-harness/src/myrm_agent_harness/agent/middlewares/approval/_edit_args.py) 的 `_restore_items`，由 [`test_edit_args_list_items.py`](../../myrm-agent-harness/tests/agent/middlewares/approval/test_edit_args_list_items.py) 钉住）。

期望值按用户意图手写，不从任一实现推出。harness 测试逐条用 `original`、`payload` 校验 `final`；前端测试逐条用 `shown`、`edits` 校验卡片回传的 `payload` 与拒绝的 `invalid`，再把全部用例敲进真实卡片；改任一端的规则或这份文件，都要让这些测试保持通过。

## Goal Controls Contract

目标控制在两处各有一份「哪个状态能做什么」：服务端路由与 IM 命令共用的规则表
[`goal_controls.py`](../../myrm-agent-server/app/services/agent/goals/goal_controls.py)，以及前端卡片、后台任务面板、`/goal` 命令据以决定给出哪些控制的那一份。
各写各的，卡片就会给出服务端必拒的按钮（例如给待人工复核的目标一个「恢复」，会绕过复核），或者漏掉服务端接受的操作。
所以把表写成数据：`goal_controls.json` 的 `controls` 是 `{控制: {from: [起点状态], to: 目标状态}}`，已经在 `to` 状态的目标不写入、直接成功；
`refusal_codes` 是服务端拒绝时 `detail.code` 的三个取值（`goal_state_conflict` 状态已变、`goal_busy` 上一回合还在收尾、`goal_not_found` 目标不存在），前端据此区分「稍后再试」「目标已变化」与普通失败。

目标写操作（状态、预算、子目标）都点名它面向的目标（`goal_id`）：对不上当前目标就拒绝，所以另一个标签页里换掉了目标，这一端的旧按钮不会作用到新目标上。
[`test_goal_controls_contract.py`](../../myrm-agent-server/tests/api/goals/test_goal_controls_contract.py)
要求服务端规则表与这份 JSON 逐项一致，并把 7 个控制 × 9 个状态共 63 对逐一打到真实的 `POST /goals/{session_id}/status`，接受与拒绝必须与表完全一致；
前端 [`goalControls.test.ts`](../../myrm-agent-frontend/src/store/chat/goals/__tests__/goalControls.test.ts) 与
[`GoalStatusHeaderActions.test.tsx`](../../myrm-agent-frontend/src/components/features/chat-window/goals/__tests__/GoalStatusHeaderActions.test.tsx)
核对前端读到的表覆盖网页端发出的全部控制，且卡片头部在每个状态下给出的按钮恰是服务端接受的那些。改服务端规则或这份文件，都要让这几条测试保持通过。
