/**
 * [INPUT]
 * ./sessionConfig::ActionMode (POS: 会话级 Agent 与模式配置类型)
 * @/lib/approval/approvalReasonCode::ApprovalReasonCode (POS: 审批理由的稳定标识)
 * @/lib/approval/bilingualText::BilingualText (POS: 一行英中双语审批文案)
 * @/lib/approval/ptcTrace::PtcTrace (POS: 脚本审批卡概览的数据形态)
 *
 * [OUTPUT]
 * ApprovalGrantDirectory, ToolApprovalRequest, CompletionStatus.
 *
 * [POS]
 * 工具审批契约。
 */

import type { ApprovalReasonCode } from '@/lib/approval/approvalReasonCode';
import type { BilingualText } from '@/lib/approval/bilingualText';
import type { PtcTrace } from '@/lib/approval/ptcTrace';

import type { ActionMode } from './sessionConfig';

export type { CommandSpan } from '@/lib/approval/shellCommandDisplay';

/** A folder an approval can also grant for the rest of the chat; `writable` is false for read-only access */
export interface ApprovalGrantDirectory {
  /** The folder exactly as the server opens it; goes back in the decision and is never shown */
  path: string;
  writable: boolean;
  /** `path` with its invisible characters escaped: what the card shows */
  displayPath: string;
}

/** What a decision sends back for each folder the person chose to grant */
export type GrantDirectoryChoice = Pick<ApprovalGrantDirectory, 'path' | 'writable'>;

/** 工具审批请求（Permission Engine 触发） */
export interface ToolApprovalRequest {
  requestId: string;
  toolName: string;
  toolInput: Record<string, unknown>;
  /** The harness's English reason, shown as written when it carries no `reasonCode` */
  reason: string;
  /** Stable code of the engine decision behind `reason`; the card words it in the viewer's language */
  reasonCode?: ApprovalReasonCode;
  /** What the coded reason is about (a path, a file name or a domain), shown inside the worded reason */
  reasonSubject?: string;
  timeoutSeconds: number;
  expiresAt: number;
  /** Action to take when timeout expires: "deny" (default) or "allow" */
  timeoutBehavior: 'deny' | 'allow';
  messageId: string;
  displayMode: 'approval' | 'handover';
  chatId: string;
  actionMode: ActionMode;
  batchId?: string;
  batchIndex?: number;
  batchSize?: number;
  /** Opaque id of the pause this card answers (one per pause, even for one task's consecutive pauses); echoed on resume so the answer can only settle this pause */
  interruptId?: string;
  /** URL-bearing tools: hostnames extracted from tool arguments */
  domains?: string[];
  /** Whether Domain HITL is active for this request */
  domainApproval?: boolean;
  /** What the tool's provider declares that calls for more care (destructiveHint, openWorldHint); never a read-only claim */
  ptcAnnotations?: Record<string, boolean>;
  /** A PTC script's tools, calls, risks and files, read from its text before it runs; present for every script approval */
  ptcTrace?: PtcTrace;
  /** Unified diff preview for file-mutating tool approvals */
  diff?: string;
  /** Pipeline segment highlight spans (shell approval UX) */
  commandSpans?: { startIndex: number; endIndex: number }[];
  /** Per-segment risk from harness risk_classifier */
  commandSpanRisks?: ('safe' | 'unknown')[];
  /** Per-segment stable reason codes for tooltip i18n */
  commandSpanReasons?: (
    'safe' | 'empty_segment' | 'redirect' | 'unknown_command' | 'unknown_subcommand' | 'invalid_flags'
  )[];
  /** Sandbox workspace root for shell approvals */
  workspaceRoot?: string;
  /** Bilingual human-readable command explanation for non-developer users */
  plainExplanation?: BilingualText;
  /** Bilingual one-line summary of what the call does, written by the harness; absent when the tool offers none */
  callSummary?: BilingualText;
  /** LLM-provided execution intent from bash_code_execute_tool.reason */
  executionIntent?: string;
  /** True when the LLM security reviewer recommended denial — user may override once */
  smartDenied?: boolean;
  /** True when the approval involves high-risk operations — Always Allow is hidden */
  hideAllowAlways?: boolean;
  /** True when the call is the user's alone to answer: no timer and no auto-approval, whatever the permission tier */
  heldForPerson?: boolean;
  /** LLM reviewer's reason for denial */
  reviewerReason?: string;
  /** Folders the harness would add if the user also grants folder access; absent when the call needs none */
  grantDirectories?: ApprovalGrantDirectory[];
  /** Script operand TOCTOU integrity protection */
  scriptOperandPath?: string;
  scriptOperandHash?: string;
  scriptOperandProtected?: boolean;
}
export type CompletionStatus =
  'complete' | 'truncated' | 'filtered' | 'budget_blocked' | 'success' | 'error' | 'cancelled';
