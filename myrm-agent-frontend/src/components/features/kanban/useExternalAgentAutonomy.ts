/**
 * [INPUT]
 * - @/hooks/settings/useStoredConfig::useStoredConfig (POS: 设置里存的外部 Agent 清单，读到之前是 undefined)
 * - @/components/features/settings/sections/integration/useExternalAgentCatalog::useExternalAgentCatalog (POS: 服务端已知 Agent 的契约目录)
 * - @/components/features/settings/sections/integration/externalAgentModel::autonomyLimit (POS: 完全自主对一个 Agent 意味着什么的纯规则)
 *
 * [OUTPUT]
 * - useExternalAgentAutonomy: what Full Autonomy leaves standing for the external agent a task names, or null while that
 *   is not known and for an agent the choice means nothing for
 * - useExternalAgentAskProof: whether that agent asks before it acts, or null while that is not known
 *
 * [POS]
 * The data behind the create form's permission choice. Which agents exist and how each is driven comes from the user's
 * stored agents and the server's catalog, never from a list kept here. The answer is null while the stored agents are
 * still being read, and for a command-line agent until the catalog has said it is one it knows, so the choice is never
 * offered on a guess.
 */
'use client';

import { useMemo } from 'react';
import {
  autonomyLimit,
  knownBackendOfCommand,
  type AutonomyLimit,
} from '@/components/features/settings/sections/integration/externalAgentModel';
import { useExternalAgentCatalog } from '@/components/features/settings/sections/integration/useExternalAgentCatalog';
import { useStoredConfig } from '@/hooks/settings/useStoredConfig';

export function useExternalAgentAutonomy(name: string): AutonomyLimit | null {
  const stored = useStoredConfig('externalAgents');
  const known = useExternalAgentCatalog();
  return useMemo(() => {
    const agent = (stored?.agents ?? []).find((candidate) => candidate.name === name);
    return agent ? autonomyLimit(agent.type, agent.command, known) : null;
  }, [stored, known, name]);
}

/** Whether the external agent a task names asks before it acts, from its contract; null while unknown. */
export function useExternalAgentAskProof(name: string): boolean | null {
  const stored = useStoredConfig('externalAgents');
  const known = useExternalAgentCatalog();
  return useMemo(() => {
    const agent = (stored?.agents ?? []).find((candidate) => candidate.name === name);
    const backend = agent ? knownBackendOfCommand(agent.command, known) : null;
    const contract = backend === null ? undefined : known.find((candidate) => candidate.backend === backend);
    return contract ? contract.asksBeforeActing : null;
  }, [stored, known, name]);
}
