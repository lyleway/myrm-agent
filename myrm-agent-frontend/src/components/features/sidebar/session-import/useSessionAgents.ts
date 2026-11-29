'use client';

/**
 * [INPUT]
 * - @/services/agentSessions::getSessionAgents (POS: which agents keep conversations to bring in, and whether this connection may ask)
 * - @/services/agentSessionTypes::SessionAgent (type only)
 *
 * [OUTPUT]
 * - useSessionAgents: the agents whose saved conversations can be brought in, once the server has answered
 *
 * [POS]
 * Asked once when the import dialog opens, before any tab is drawn, so the tabs do not change under the user's hand. A
 * connection that may not read them, and a server that does not answer, both leave no agents: the dialog then offers
 * the file and the pasted text only.
 */

import { useEffect, useState } from 'react';
import { getSessionAgents } from '@/services/agentSessions';
import type { SessionAgent } from '@/services/agentSessionTypes';

export interface SessionAgents {
  loading: boolean;
  agents: SessionAgent[];
}

export function useSessionAgents(): SessionAgents {
  const [agents, setAgents] = useState<SessionAgent[] | null>(null);

  useEffect(() => {
    getSessionAgents()
      .then((catalog) => (catalog.available ? catalog.agents : []))
      .catch((): SessionAgent[] => [])
      .then(setAgents);
  }, []);

  return { loading: agents === null, agents: agents ?? [] };
}
