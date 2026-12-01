/**
 * [INPUT]
 * ./part1, ./part2, ./part3 导出的事件接口 (POS: SSE 分片)
 *
 * [OUTPUT]
 * AgentStreamEvent 联合类型。
 *
 * [POS]
 * 全部 SSE 事件的 discriminated union。
 */

import type { AgentCancelledStreamEvent } from './part1';
import type {
  ArtifactContentStreamEvent,
  ArtifactFocusStreamEvent,
  ArtifactsStreamEvent,
  CapabilityGapStreamEvent,
  SkillGapStreamEvent,
  PhaseTransitionStreamEvent,
  PlanUpdateStreamEvent,
  ErrorStreamEvent,
  MessageStreamEvent,
  RateLimitThrottledStreamEvent,
  RateLimitUpdatedStreamEvent,
  RateLimitWarningStreamEvent,
  RedirectedStreamEvent,
  RiskBlockedStreamEvent,
  SessionRecordingStreamEvent,
  SourcesStreamEvent,
  SteeringStreamEvent,
  SteeringUnreadStreamEvent,
  TasksStepsStreamEvent,
  TokenUsageStreamEvent,
  ToolCancelledStreamEvent,
  ToolEvictedRefStreamEvent,
  ToolEndStreamEvent,
  ToolFailureStreamEvent,
  ToolHeartbeatStreamEvent,
  ToolStartStreamEvent,
  ToolStdoutChunkStreamEvent,
  UIUpdateStreamEvent,
} from './part1';
import type {
  ApprovalRequiredStreamEvent,
  ClarificationRequiredStreamEvent,
  ToolApprovalRequestStreamEvent,
} from './part1Approval';
import type {
  CaptchaStreamEvent,
  CatchupSnapshotStreamEvent,
  ContextOverflowResetStreamEvent,
  ContextReferenceWarningStreamEvent,
  CouncilPhaseStreamEvent,
  GoalStatusStreamEvent,
  IterationLimitReachedStreamEvent,
  MemoryBriefStreamEvent,
  MessageEndStreamEvent,
  ModelFailoverStreamEvent,
  ModelRecoveryStreamEvent,
  PrivacyLevelStreamEvent,
  PrivacyRouteStreamEvent,
  ReasoningStreamEvent,
  RoutingDecisionStreamEvent,
  StatusStreamEvent,
  SubagentCompletionStreamEvent,
  SubagentLogStreamEvent,
  SubagentProgressStreamEvent,
  SubagentStaleStreamEvent,
  SubagentStartStreamEvent,
  ToolsSnapshotStreamEvent,
  VerificationVerdictStreamEvent,
} from './part2';
import type {
  BrowserTakeoverCompletedStreamEvent,
  BrowserTakeoverRequestedStreamEvent,
  BrowserViewUpdateStreamEvent,
  DesktopControlApprovalRequestStreamEvent,
  DesktopEnvelopeProgressStreamEvent,
  DesktopViewUpdateStreamEvent,
  FileDiffStreamEvent,
  FileMutationFailedStreamEvent,
  FissionTopologyUpdateStreamEvent,
  MissingSemanticsBlockedStreamEvent,
  PrivacyLadderBlockedStreamEvent,
  ProgressStreamEvent,
  PtcNotifyStreamEvent,
  ToolImageOutputStreamEvent,
} from './part3';

export type AgentStreamEvent =
  | CatchupSnapshotStreamEvent
  | PtcNotifyStreamEvent
  | RateLimitUpdatedStreamEvent
  | RateLimitWarningStreamEvent
  | RateLimitThrottledStreamEvent
  | ErrorStreamEvent
  | AgentCancelledStreamEvent
  | TasksStepsStreamEvent
  | PlanUpdateStreamEvent
  | ToolHeartbeatStreamEvent
  | SourcesStreamEvent
  | ToolApprovalRequestStreamEvent
  | ApprovalRequiredStreamEvent
  | ClarificationRequiredStreamEvent
  | RedirectedStreamEvent
  | ArtifactFocusStreamEvent
  | RiskBlockedStreamEvent
  | SessionRecordingStreamEvent
  | CouncilPhaseStreamEvent
  | CapabilityGapStreamEvent
  | SkillGapStreamEvent
  | PhaseTransitionStreamEvent
  | SteeringStreamEvent
  | SteeringUnreadStreamEvent
  | ToolStartStreamEvent
  | ToolEndStreamEvent
  | ToolFailureStreamEvent
  | ToolStdoutChunkStreamEvent
  | ToolCancelledStreamEvent
  | ToolEvictedRefStreamEvent
  | TokenUsageStreamEvent
  | MessageStreamEvent
  | MemoryBriefStreamEvent
  | ArtifactsStreamEvent
  | ArtifactContentStreamEvent
  | UIUpdateStreamEvent
  | MessageEndStreamEvent
  | ReasoningStreamEvent
  | StatusStreamEvent
  | CaptchaStreamEvent
  | ModelFailoverStreamEvent
  | ModelRecoveryStreamEvent
  | ToolsSnapshotStreamEvent
  | RoutingDecisionStreamEvent
  | PrivacyLevelStreamEvent
  | PrivacyRouteStreamEvent
  | SubagentStartStreamEvent
  | SubagentProgressStreamEvent
  | SubagentLogStreamEvent
  | SubagentCompletionStreamEvent
  | SubagentStaleStreamEvent
  | FileDiffStreamEvent
  | FileMutationFailedStreamEvent
  | ToolImageOutputStreamEvent
  | BrowserViewUpdateStreamEvent
  | DesktopViewUpdateStreamEvent
  | DesktopControlApprovalRequestStreamEvent
  | BrowserTakeoverRequestedStreamEvent
  | BrowserTakeoverCompletedStreamEvent
  | IterationLimitReachedStreamEvent
  | ContextOverflowResetStreamEvent
  | ContextReferenceWarningStreamEvent
  | GoalStatusStreamEvent
  | FissionTopologyUpdateStreamEvent
  | VerificationVerdictStreamEvent
  | DesktopEnvelopeProgressStreamEvent
  | ProgressStreamEvent
  | PrivacyLadderBlockedStreamEvent
  | MissingSemanticsBlockedStreamEvent;
