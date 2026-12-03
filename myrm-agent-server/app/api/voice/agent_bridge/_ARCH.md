# app/api/voice/agent_bridge 子包架构

语音会话的 STT→Agent 桥。`VoiceAgentBridge` 是一个持有会话状态的 dataclass，行为按职责拆成四个 mixin；`app.api.voice.agent_bridge` 导入路径不变。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 子域出口 | 聚合 `VoiceAgentBridge`、`_extract_speakable_segments` / `_log_turn_latency` 等测试与调用方使用的符号 | — |
| `common.py` | 辅助 | `_TranscriptEntry`、logger、`speaks_chinese`（按会话 STT 语言选中文还是英文：口头提示与后台任务通知共用这一处判断）与全部语音常量（句末正则、逐句朗读的字符下限、transcript 上限、Supervisor 超时、中英文提示文案、打断 TTL） | ✅ |
| `host.py` | 辅助 | `VoiceBridgeHost`：四个 mixin 共用的会话状态字段与跨 mixin 方法的签名，只在这一处声明（方法签名在 `TYPE_CHECKING` 块里，运行时不存在，不会盖住真正的实现）；四个 mixin 继承它，`VoiceAgentBridge` 的 dataclass 字段与它同名同型，所以拼错共享字段、改错可空性都会被严格类型检查报出来 | ✅ |
| `bridge.py` | 核心 | `@dataclass VoiceAgentBridge(TurnMixin, StreamMixin, ParamsMixin, TtsMixin)`：会话状态字段（ws、config、agent/chat id、锁、取消令牌、transcript、TTS 事件），名字与类型同 `host.py` | ✅ |
| `turn.py` | 核心 | `handle_stt_final`（一轮语音：取消旧回合 → 跑 Agent → TTS）、`_cancel_current_turn`、`_handle_approval_required`（把审批帧转给页面，不在后端武装计时器：`app/api/voice` 里没有 `arm_interrupt_timeout` 的调用，到期由页面的 `ToolApprovalExpiryWatcher` 按帧里的到期时刻作答；页面不在时没人作答，这种情形没测过）、`_send_json`、延迟日志 | ✅ |
| `streams.py` | 核心 | Fast-Lane 判定与消费、带监督的 Agent 流消费（超时移交后台；只有绑定了聊天的会话才移交，因为移交的任务经来源聊天告知用户，没绑聊天的会话把长回合在前台跑完，不把答案交给一个没人会收到回音的任务）、后台交接、可朗读片段切分。交接先派发再告知：移交的 Kanban 任务带 `inherit_approval_policy` 标记（按用户保存的审批策略判，不被看板 worker 强制免审批，与前台回合同一份安全配置；该问的步骤会让任务阻塞等人）与会话语言的 `locale`（任务的聊天通知与口头提示同一种语言），派发成功才朗读「已移到后台」并发带 `handoff_background` 的 `agent_response`，回合以这句提示作为文本结束，不再接兜底播报与 `agent_error`；没派发出去（没有处理器、或派发抛错）时回合以空文本结束，由 `handle_stt_final` 的兜底播报让用户听到一次失败，不声称任务在后台 | ✅ |
| `params.py` | 核心 | `_build_agent_params`：为语音回合构造 `GeneralAgentParams`（profile、已保存的安全配置 `security_config_raw` 与智能体档案的安全覆盖、web fetch 门控、模型 rebuild）；保存的配置必须在构建参数里：新建的智能体第一次运行会再应用构建时的策略，缺了它，新对话第一次运行按默认策略判审批（默认的倒计时秒数，保存的规则与 YOLO 不生效） | ✅ |
| `tts.py` | 核心 | TTS 分段流式发送（没有字词的碎片不送去合成，短句照常朗读，不受合成器默认下限的影响）、工作中提示、兜底播报、`cancel_tts` 与打断闩锁 | ✅ |

## 依赖关系

- 上游：`myrm_agent_harness.utils.runtime.cancellation`、`app.ai_agents`（`GeneralAgentParams`）、`app.channels.types`（`VoiceConfig`）、FastAPI `WebSocket`
- 下游：`app/api/voice/realtime.py` 等语音入口、`tests/api/voice`
