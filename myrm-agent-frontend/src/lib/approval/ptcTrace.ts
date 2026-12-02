/**
 * [INPUT]
 * - 审批载荷里的 `ptc_trace`（harness `script_card.py::script_trace` 在脚本运行前照脚本文本读出的逐工具摘要）
 *
 * [OUTPUT]
 * - PtcRisk / PtcClaims / PtcTraceTool / PtcTrace: 摘要的前端形态
 * - parsePtcTrace: 把线上载荷读成 PtcTrace；读不出任何工具时返回 undefined
 *
 * [POS]
 * 脚本审批卡概览（`components/approval/PtcTraceSummary.tsx`）的数据入口，由 `buildToolApprovalRequest` 调用。
 * 载荷来自 harness，但形态在边界处核对一次：缺项取保守值，认不得的最高风险改由所列工具推出，不会因此少报风险。
 */

/** Worst first; `none` means no listed tool is a payment or carries a claim that calls for care. */
export type PtcRisk = 'spend' | 'destructive' | 'openWorld' | 'none';

/** What a tool's provider declares that calls for more care; a read-only claim is never carried. */
export interface PtcClaims {
  destructiveHint?: boolean;
  openWorldHint?: boolean;
}

export interface PtcTraceTool {
  /** `mcp__{server}__{tool}`, or `skill.function` for an import no skill answers to. */
  tool: string;
  /** Call sites that name the tool; 0 when the script only imports it or calls it through a variable. */
  calls: number;
  /** The host reads the tool, or one of its calls, as a payment or transfer. */
  spends: boolean;
  claims: PtcClaims;
  /** Host files the literal arguments of its calls name, as the script typed them. */
  paths: string[];
}

export interface PtcTrace {
  /** The listed tools, riskiest first; the harness lists at most 20, `toolCount` counts them all. */
  tools: PtcTraceTool[];
  toolCount: number;
  /** A lower bound when the script has more call sites than the harness reads. */
  callCount: number;
  /** The worst risk over every tool of the script, listed or not. */
  highestRisk: PtcRisk;
  /** The summary is not the whole script: tools or paths were left out, a path was cut, or counts are lower bounds. */
  truncated: boolean;
}

const RISKS: readonly PtcRisk[] = ['spend', 'destructive', 'openWorld', 'none'];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function count(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
}

function parseClaims(raw: unknown): PtcClaims {
  const claims = isRecord(raw) ? raw : {};
  return {
    ...(claims.destructiveHint === true ? { destructiveHint: true } : {}),
    ...(claims.openWorldHint === true ? { openWorldHint: true } : {}),
  };
}

function parseTool(raw: unknown): PtcTraceTool | undefined {
  if (!isRecord(raw) || typeof raw.tool !== 'string' || !raw.tool) {
    return undefined;
  }
  return {
    tool: raw.tool,
    calls: count(raw.calls),
    spends: raw.spends === true,
    claims: parseClaims(raw.claims),
    paths: Array.isArray(raw.paths)
      ? [...new Set(raw.paths.filter((path): path is string => typeof path === 'string' && !!path))]
      : [],
  };
}

function riskOf(tool: PtcTraceTool): PtcRisk {
  if (tool.spends) {
    return 'spend';
  }
  if (tool.claims.destructiveHint) {
    return 'destructive';
  }
  return tool.claims.openWorldHint ? 'openWorld' : 'none';
}

/**
 * The worse of what the payload says and what the listed tools show: the payload's own figure covers the tools it did
 * not list, the listed tools cover a figure that is missing or one the card does not know. The card never reads less.
 */
function worstRisk(claimed: unknown, tools: readonly PtcTraceTool[]): PtcRisk {
  const risks = tools.map(riskOf);
  const known = RISKS.find((risk) => risk === claimed);
  if (known) {
    risks.push(known);
  }
  return risks.reduce<PtcRisk>((worst, risk) => (RISKS.indexOf(risk) < RISKS.indexOf(worst) ? risk : worst), 'none');
}

/**
 * The trace an approval payload carries, or `undefined` when it names no tool a card could list.
 *
 * A tool entry without a name is dropped and a file named twice (display redaction can make two paths read alike)
 * is listed once. A count the payload leaves out or understates is raised to what the listed
 * tools add up to, a listing shorter than `toolCount` is marked truncated whatever the payload says, and the highest
 * risk is never lower than a listed tool's.
 */
export function parsePtcTrace(raw: unknown): PtcTrace | undefined {
  if (!isRecord(raw) || !Array.isArray(raw.tools)) {
    return undefined;
  }
  const tools = raw.tools.flatMap((entry) => parseTool(entry) ?? []);
  if (tools.length === 0) {
    return undefined;
  }
  const toolCount = Math.max(tools.length, count(raw.toolCount));
  return {
    tools,
    toolCount,
    callCount: Math.max(
      tools.reduce((sum, tool) => sum + tool.calls, 0),
      count(raw.callCount),
    ),
    highestRisk: worstRisk(raw.highestRisk, tools),
    truncated: raw.truncated === true || toolCount > tools.length,
  };
}
