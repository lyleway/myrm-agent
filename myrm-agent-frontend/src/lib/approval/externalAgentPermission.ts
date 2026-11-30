/**
 * [INPUT]
 * - @/lib/utils/typeUtils::asRecord (POS: safe dictionary access for server payloads)
 *
 * [OUTPUT]
 * - RuleKind, RuleOffer, ExternalAgentRequest: what an external agent's permission request says, and the standing rule it offers
 * - normalizeExternalAgentRequest: reads those fields from an approval's payload
 * - isRemoteRuleRefusal: whether a response refused the standing-rule offer because of the connection it came over
 *
 * [POS]
 * Contract of an external agent's permission approval with the server (`external_agent_permission`): the card shows who asks and
 * what for, and offers "always allow" only when the request carries a rule offer. The server refuses an offer taken over a
 * connection that is not the person's own machine with a 409 (a 403 would log the user out), so the approval stays open and
 * the person can still allow it once.
 */

import { asRecord } from '@/lib/utils/typeUtils';

export type RuleKind = 'edit' | 'execute';

/** The standing rule a request qualifies for: what it would cover (`label`) and how long it would last. */
export interface RuleOffer {
  kind: RuleKind;
  /** The command, or the folders, the rule would cover. */
  label: string;
  ttlSeconds: number;
}

/**
 * The agent that asks, the kind of its action, the files it names, its workspace, what it is working on when no chat shows
 * it (a kanban task's title), and the standing rule the request offers.
 */
export interface ExternalAgentRequest {
  agent?: string;
  kind?: string;
  paths?: string[];
  workspace?: string;
  subject?: string;
  ruleOffer?: RuleOffer;
}

const text = (value: unknown): string | undefined => (typeof value === 'string' && value !== '' ? value : undefined);

function toRuleOffer(value: unknown): RuleOffer | undefined {
  const { kind, label, ttl_seconds: ttl } = asRecord(value);
  const shown = text(label);
  if ((kind !== 'edit' && kind !== 'execute') || shown === undefined) {
    return undefined;
  }
  return typeof ttl === 'number' && Number.isFinite(ttl) && ttl > 0
    ? { kind, label: shown, ttlSeconds: ttl }
    : undefined;
}

export function normalizeExternalAgentRequest(payload: Record<string, unknown>): ExternalAgentRequest {
  const paths = Array.isArray(payload.paths) ? payload.paths.filter((path): path is string => !!text(path)) : [];
  return {
    agent: text(payload.agent),
    kind: text(payload.kind),
    paths: paths.length > 0 ? paths : undefined,
    workspace: text(payload.workspace),
    subject: text(payload.subject),
    ruleOffer: toRuleOffer(payload.rule_offer),
  };
}

/** Reads the machine-readable reason of an error answer, which the server sends bare or under `detail`. */
export async function isRemoteRuleRefusal(response: Response): Promise<boolean> {
  if (response.status !== 409) {
    return false;
  }
  const body = asRecord(await response.json().catch(() => null));
  const details = asRecord(asRecord(body.detail ?? body).error).details;
  return (
    Array.isArray(details) &&
    details.some((detail) => asRecord(detail).field === 'reason' && asRecord(detail).issue === 'remote')
  );
}
