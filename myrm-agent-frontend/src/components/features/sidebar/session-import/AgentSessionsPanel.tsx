'use client';

/**
 * [INPUT]
 * - agents: the agents whose saved conversations can be read (never empty)
 * - onImported: a conversation was brought in
 * - onOpen: open the chat that already holds a conversation
 * - @/services/agentSessions::importAgentSession, classifySessionError (POS: bring one conversation into a chat, and why a request failed)
 * - ./useSavedSessions (POS: the pages of an agent's conversations)
 *
 * [OUTPUT]
 * - AgentSessionsPanel: pick an agent, (for those that list by folder) a folder, and a conversation to bring in
 *
 * [POS]
 * The "On this computer" tab. The conversations are read from the agent itself, so what is listed is what the agent
 * would resume. Failures are worded from their reason in the user's language; nothing the server says is shown.
 */

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/primitives/button';
import { Skeleton } from '@/components/primitives/skeleton';
import { cn } from '@/lib/utils/classnameUtils';
import { classifySessionError, importAgentSession } from '@/services/agentSessions';
import type { SavedSession, SessionAgent, SessionFailure } from '@/services/agentSessionTypes';
import { AgentFolderField } from './AgentFolderField';
import type { ImportDone } from './ImportDoneCard';
import { SavedSessionList } from './SavedSessionList';
import { useSavedSessions } from './useSavedSessions';
import { useSessionFailureText } from './useSessionFailureText';

export interface AgentSessionsPanelProps {
  agents: SessionAgent[];
  onImported: (done: ImportDone) => void;
  onOpen: (chatId: string) => void;
}

export function AgentSessionsPanel({ agents, onImported, onOpen }: AgentSessionsPanelProps) {
  const t = useTranslations('chat.import');
  const failureText = useSessionFailureText();
  const [selected, setSelected] = useState(agents[0].name);
  const [folder, setFolder] = useState<string | null>(null);
  const [importing, setImporting] = useState<string | null>(null);
  const [importFailure, setImportFailure] = useState<SessionFailure | null>(null);

  const agent = agents.find((candidate) => candidate.name === selected) ?? agents[0];
  const list = useSavedSessions(agent, folder);

  const chooseAgent = (name: string) => {
    setSelected(name);
    setImportFailure(null);
  };

  const bringIn = async (session: SavedSession) => {
    setImporting(session.sessionId);
    setImportFailure(null);
    try {
      const imported = await importAgentSession({
        agent: agent.name,
        sessionId: session.sessionId,
        folder: agent.needsFolder ? (folder ?? undefined) : undefined,
      });
      onImported({
        kind: 'saved',
        title: session.title.trim() || t('sessionUntitled'),
        chatId: imported.chatId,
        agent: agent.name,
        created: imported.created,
        continues: imported.continues,
      });
    } catch (error) {
      setImportFailure(classifySessionError(error));
      setImporting(null);
    }
  };

  return (
    <div className="space-y-4" data-testid="import-machine-panel">
      {agents.length > 1 && (
        <fieldset className="min-w-0">
          <legend className="sr-only">{t('agentsLabel')}</legend>
          <div className="flex flex-wrap gap-1.5">
            {agents.map((candidate) => (
              <button
                key={candidate.name}
                type="button"
                aria-pressed={candidate.name === agent.name}
                onClick={() => chooseAgent(candidate.name)}
                className={cn(
                  'rounded-full border px-3 py-1.5 text-xs font-medium transition-colors',
                  candidate.name === agent.name
                    ? 'border-primary/40 bg-primary/10 text-foreground'
                    : 'border-border/60 bg-muted/40 text-muted-foreground hover:text-foreground',
                )}
              >
                {candidate.name}
              </button>
            ))}
          </div>
        </fieldset>
      )}

      {agent.needsFolder && <AgentFolderField folder={folder} agent={agent.name} onConfirm={setFolder} />}

      {list.status === 'loading' && (
        <div className="space-y-2" aria-busy="true">
          <span className="sr-only">{t('sessionsLoading')}</span>
          {[0, 1, 2].map((row) => (
            <Skeleton key={row} className="h-14 rounded-xl" />
          ))}
        </div>
      )}

      {list.status === 'failed' && list.failure !== null && (
        <div
          className="flex items-center justify-between gap-3 rounded-xl border border-border/50 bg-card/60 p-3"
          role="alert"
        >
          <p className="text-xs text-destructive-text">{failureText(list.failure)}</p>
          <Button type="button" variant="outline" size="sm" onClick={list.reload}>
            {t('sessionsRetry')}
          </Button>
        </div>
      )}

      {list.status === 'ready' && list.sessions.length === 0 && (
        <p className="rounded-xl border border-dashed border-border/60 px-4 py-8 text-center text-sm text-muted-foreground">
          {t(agent.needsFolder ? 'sessionsEmptyFolder' : 'sessionsEmpty')}
        </p>
      )}

      {list.status === 'ready' && list.sessions.length > 0 && (
        <SavedSessionList
          sessions={list.sessions}
          showFolder={!agent.needsFolder}
          importing={importing}
          hasMore={list.hasMore}
          loadingMore={list.loadingMore}
          failure={list.failure}
          onImport={(session) => void bringIn(session)}
          onOpen={onOpen}
          onMore={list.loadMore}
          onRetry={list.failure === 'invalid_cursor' ? list.reload : list.loadMore}
        />
      )}

      {importFailure !== null && (
        <p className="text-xs text-destructive-text" role="alert">
          {failureText(importFailure)}
        </p>
      )}
    </div>
  );
}
