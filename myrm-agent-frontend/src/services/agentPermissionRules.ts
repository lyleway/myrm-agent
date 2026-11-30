/**
 * [INPUT]
 * - @/services/api::apiClient (POS: centralized frontend API client adapter)
 * - @/lib/approval/externalAgentPermission::RuleKind (POS: the kinds of standing rule an approval card can offer)
 *
 * [OUTPUT]
 * - PermissionRule: a standing allow of an external agent in one chat, as the person was told of it
 * - listPermissionRules, revokePermissionRule, revokeAllPermissionRules
 *
 * [POS]
 * Client service layer for the standing permission rules of a chat: what the person let external agents do without asking,
 * to look at and take back. A rule is created only on the approval card (approving with "always allow"), so this layer only
 * reads and revokes. Revoking answers the rules that remain, so a screen shows the result without asking again. Requests
 * are silent: the bar words a failure in the user's language.
 */

import type { RuleKind } from '@/lib/approval/externalAgentPermission';
import { apiClient } from './api';

export interface PermissionRule {
  id: string;
  agent: string;
  kind: RuleKind;
  /** The command, or the folders, the rule covers. */
  label: string;
  /** Epoch milliseconds; the rule covers nothing from then on. */
  expiresAt: number;
}

interface PermissionRuleBody {
  id: string;
  agent: string;
  kind: RuleKind;
  label: string;
  expires_at: number;
}

interface PermissionRulesBody {
  rules: PermissionRuleBody[];
}

const BASE = '/external-agents/permission-rules';

const toRules = ({ rules }: PermissionRulesBody): PermissionRule[] =>
  rules.map(({ id, agent, kind, label, expires_at }) => ({ id, agent, kind, label, expiresAt: expires_at * 1000 }));

/** The rules of the chat that still stand, oldest first. */
export async function listPermissionRules(chatId: string): Promise<PermissionRule[]> {
  return toRules(await apiClient.get<PermissionRulesBody>(BASE, { params: { chat_id: chatId }, silent: true }));
}

/** Takes one rule back; answers the rules that remain. */
export async function revokePermissionRule(chatId: string, ruleId: string): Promise<PermissionRule[]> {
  return toRules(
    await apiClient.delete<PermissionRulesBody>(`${BASE}/${encodeURIComponent(ruleId)}`, {
      params: { chat_id: chatId },
      silent: true,
    }),
  );
}

/** Takes every rule of the chat back. */
export async function revokeAllPermissionRules(chatId: string): Promise<PermissionRule[]> {
  return toRules(await apiClient.delete<PermissionRulesBody>(BASE, { params: { chat_id: chatId }, silent: true }));
}
