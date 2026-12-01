# types/agentStream/

`AgentStreamEvent` 联合类型分片（控制 TypeScript 单文件体积）。

| 文件                                                                          | 职责                                                                                                                                                                                                                                                                                                                                                          |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `part1.ts` / `part1Approval.ts` / `part2.ts` / `part2Catchup.ts` / `part3.ts` | 事件 payload 分片定义（`part1Approval.ts` 为让运行停下来等人答复的事件：工具审批、审批提示、澄清提问；`part2Catchup.ts` 为 catchup_snapshot 事件，含已登记的生成媒体 `media_generated`；含 `memory_brief`、`memory_brief_snapshot_id`、`memory_brief_status(source)` + `injection` 契约；`steering_unread` 载荷为回合自行结束时交还的、模型没读到的转向指令；`part3.ts` 末尾的 `progress`（回合首帧，没有 messageId）、`privacy_ladder_blocked`、`missing_semantics_blocked` 是服务端流层自发的帧，不在 harness 事件枚举里，也要登记，否则会被入站白名单当作未知事件丢弃） |
| `union.ts`                                                                    | 合并为 `AgentStreamEvent` 导出                                                                                                                                                                                                                                                                                                                                |

由 `types/index.ts` 再导出；SSE handler 与 `knownSseEventTypes` 消费。
