import type { ApprovalGrantDirectory, ToolApprovalRequest } from '@/store/chat/types';
import type { ActionMode } from '@/store/chat/types/sessionConfig';

import { parseApprovalReasonCode } from '@/lib/approval/approvalReasonCode';
import { type BilingualText, parseBilingualText } from '@/lib/approval/bilingualText';
import { parsePtcTrace } from '@/lib/approval/ptcTrace';
import { parseCommandSpanReasons, parseCommandSpanRisks, parseCommandSpans } from '@/lib/approval/shellCommandDisplay';

/** One entry of `actionRequests` as the harness sends it; the fields a card reads are checked in `buildToolApprovalRequest`. */
export interface ApprovalActionPayload {
  action: string;
  args: Record<string, unknown>;
  description: string;
  reasonCode?: unknown;
  reasonSubject?: unknown;
  domains?: string[];
  ptc_annotations?: Record<string, boolean>;
  ptc_trace?: unknown;
  command_spans?: unknown;
  command_span_risks?: unknown;
  command_span_reasons?: unknown;
  plain_explanation?: unknown;
  callSummary?: unknown;
  execution_intent?: unknown;
  reviewerReason?: string;
  scriptOperandPath?: string;
  scriptOperandHash?: string;
  grantDirectories?: unknown;
}

interface ApprovalExtensionsPayload {
  timeout: {
    seconds: number;
    expiresAt: number;
    behavior?: 'deny' | 'allow';
  };
  displayMode: ToolApprovalRequest['displayMode'];
  workspaceRoot?: string;
}

/** What the harness says about one card of an approval payload (`reviewConfigs[i]`). */
export interface ApprovalReviewConfig {
  domainApproval?: boolean;
  smartDenied?: boolean;
  hideAllowAlways?: boolean;
  heldForPerson?: boolean;
  scriptOperandProtected?: boolean;
}

interface BuildToolApprovalRequestParams {
  action: ApprovalActionPayload;
  reviewConfig?: ApprovalReviewConfig;
  requestId: string;
  messageId: string;
  chatId: string;
  actionMode: ActionMode;
  extensions: ApprovalExtensionsPayload;
  batchId?: string;
  batchIndex?: number;
  batchSize?: number;
  interruptId?: string;
}

/**
 * The folders the harness planned for "also grant folder access"; malformed entries are dropped, one without the
 * escaped `displayPath` too, since the card would have nothing safe to show. A path is kept exactly as planned because
 * it goes back to the server as the grant: a folder whose name ends in a space is not the folder without it.
 */
function parseGrantDirectories(raw: unknown): ApprovalGrantDirectory[] | undefined {
  if (!Array.isArray(raw)) {
    return undefined;
  }
  const directories: ApprovalGrantDirectory[] = [];
  for (const item of raw) {
    const { path, writable, displayPath } = (item ?? {}) as {
      path?: unknown;
      writable?: unknown;
      displayPath?: unknown;
    };
    if (typeof path === 'string' && path.trim() && typeof displayPath === 'string' && displayPath.trim()) {
      directories.push({ path, writable: writable === true, displayPath });
    }
  }
  return directories.length > 0 ? directories : undefined;
}

/** The reason's stable code with its subject; neither when the code is absent or one the card has no copy for. */
function parseReasonCode(code: unknown, subject: unknown): Pick<ToolApprovalRequest, 'reasonCode' | 'reasonSubject'> {
  const reasonCode = parseApprovalReasonCode(code);
  if (!reasonCode) {
    return {};
  }
  const reasonSubject = typeof subject === 'string' ? subject.trim() : '';
  return { reasonCode, reasonSubject: reasonSubject || undefined };
}

/** The call's one-line summary, kept only when both languages carry text: a card never shows a half-translated line. */
function parseCallSummary(value: unknown): BilingualText | undefined {
  const summary = parseBilingualText(value);
  return summary && summary.en.trim() && summary.zh.trim() ? summary : undefined;
}

export function buildToolApprovalRequest({
  action,
  reviewConfig,
  requestId,
  messageId,
  chatId,
  actionMode,
  extensions,
  batchId,
  batchIndex,
  batchSize,
  interruptId,
}: BuildToolApprovalRequestParams): ToolApprovalRequest {
  const shellCommand =
    typeof action.args.command === 'string'
      ? action.args.command
      : typeof action.args.code === 'string'
        ? action.args.code
        : '';

  const commandSpans = parseCommandSpans(action.command_spans, shellCommand.length);
  const diff =
    typeof action.args.patch === 'string' && action.args.patch.trim()
      ? action.args.patch.trim()
      : typeof action.args.diff === 'string' && action.args.diff.trim()
        ? action.args.diff.trim()
        : undefined;

  return {
    requestId,
    toolName: action.action,
    toolInput: action.args,
    diff,
    reason: action.description,
    ...parseReasonCode(action.reasonCode, action.reasonSubject),
    timeoutSeconds: extensions?.timeout?.seconds ?? 60,
    expiresAt: extensions?.timeout?.expiresAt ?? 0,
    timeoutBehavior: extensions?.timeout?.behavior || 'deny',
    messageId,
    displayMode: extensions?.displayMode,
    batchId,
    batchIndex,
    batchSize,
    interruptId,
    chatId,
    actionMode,
    domains: Array.isArray(action.domains) ? action.domains : undefined,
    domainApproval: reviewConfig?.domainApproval === true ? true : undefined,
    ptcAnnotations: action.ptc_annotations,
    ptcTrace: parsePtcTrace(action.ptc_trace),
    commandSpans,
    commandSpanRisks: commandSpans ? parseCommandSpanRisks(action.command_span_risks, commandSpans.length) : undefined,
    commandSpanReasons: commandSpans
      ? parseCommandSpanReasons(action.command_span_reasons, commandSpans.length)
      : undefined,
    workspaceRoot: extensions.workspaceRoot,
    plainExplanation: parseBilingualText(action.plain_explanation),
    callSummary: parseCallSummary(action.callSummary),
    executionIntent:
      typeof action.execution_intent === 'string' && action.execution_intent.trim()
        ? action.execution_intent.trim()
        : undefined,
    smartDenied: reviewConfig?.smartDenied === true ? true : undefined,
    hideAllowAlways: reviewConfig?.hideAllowAlways === true ? true : undefined,
    heldForPerson: reviewConfig?.heldForPerson === true ? true : undefined,
    reviewerReason: action.reviewerReason,
    grantDirectories: parseGrantDirectories(action.grantDirectories),
    scriptOperandPath:
      typeof action.scriptOperandPath === 'string' && action.scriptOperandPath ? action.scriptOperandPath : undefined,
    scriptOperandHash:
      typeof action.scriptOperandHash === 'string' && action.scriptOperandHash ? action.scriptOperandHash : undefined,
    scriptOperandProtected: reviewConfig?.scriptOperandProtected === true ? true : undefined,
  };
}
