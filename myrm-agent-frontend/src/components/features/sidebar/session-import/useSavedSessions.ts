'use client';

/**
 * [INPUT]
 * - @/services/agentSessions::listAgentSessions, classifySessionError (POS: the pages of an agent's saved conversations, and why a request failed)
 * - @/services/agentSessionTypes::SavedSession, SessionAgent, SessionFailure (type only)
 *
 * [OUTPUT]
 * - SavedSessions: what a list shows and the two ways it moves (`loadMore`, `reload`)
 * - useSavedSessions: the conversations an agent saved, a page at a time
 *
 * [POS]
 * Reads the first page as soon as the question is complete (an agent that lists by folder needs the folder first) and the
 * next ones on request. An answer to an earlier question (another agent or folder, or a list asked for again) is
 * dropped, so a slow agent never overwrites the list the user moved on to.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { classifySessionError, listAgentSessions } from '@/services/agentSessions';
import type { SavedSession, SessionAgent, SessionFailure } from '@/services/agentSessionTypes';

export interface SavedSessions {
  /** `idle`: nothing is asked yet, because an agent that lists by folder has no folder. */
  status: 'idle' | 'loading' | 'ready' | 'failed';
  sessions: SavedSession[];
  hasMore: boolean;
  loadingMore: boolean;
  /** Why the first page, or a later one, could not be read. */
  failure: SessionFailure | null;
  loadMore: () => void;
  /** Reads the list again from its first page. */
  reload: () => void;
}

interface Listing {
  /** The question this answers; a listing of another question is not shown. */
  key: string;
  status: 'ready' | 'failed';
  sessions: SavedSession[];
  nextCursor: string | null;
  loadingMore: boolean;
  failure: SessionFailure | null;
}

/** A page can repeat a conversation the one before ended on when the agent saved another meanwhile. */
function unseen(known: SavedSession[], page: SavedSession[]): SavedSession[] {
  const ids = new Set(known.map((session) => session.sessionId));
  return page.filter((session) => !ids.has(session.sessionId));
}

export function useSavedSessions(agent: SessionAgent | null, folder: string | null): SavedSessions {
  const agentName = agent?.name ?? null;
  const asksFolder = agent?.needsFolder ?? false;
  const wantedFolder = asksFolder ? folder : null;
  const key = agentName !== null && (!asksFolder || folder !== null) ? `${agentName}\u0000${wantedFolder ?? ''}` : null;

  const [listing, setListing] = useState<Listing | null>(null);
  const [attempt, setAttempt] = useState(0);
  // Moves on whenever a question is asked, so the answer to an earlier one finds the number it started with gone.
  const generation = useRef(0);

  useEffect(() => {
    if (agentName === null || key === null) {
      return;
    }
    const mine = ++generation.current;
    listAgentSessions({ agent: agentName, folder: wantedFolder ?? undefined })
      .then((page) => {
        if (generation.current === mine) {
          setListing({
            key,
            status: 'ready',
            sessions: page.sessions,
            nextCursor: page.nextCursor,
            loadingMore: false,
            failure: null,
          });
        }
      })
      .catch((error: unknown) => {
        if (generation.current === mine) {
          setListing({
            key,
            status: 'failed',
            sessions: [],
            nextCursor: null,
            loadingMore: false,
            failure: classifySessionError(error),
          });
        }
      });
  }, [agentName, key, wantedFolder, attempt]);

  const current = listing !== null && listing.key === key ? listing : null;

  const loadMore = useCallback(() => {
    if (current === null || agentName === null || current.nextCursor === null || current.loadingMore) {
      return;
    }
    const mine = generation.current;
    setListing({ ...current, loadingMore: true, failure: null });
    listAgentSessions({ agent: agentName, folder: wantedFolder ?? undefined, cursor: current.nextCursor })
      .then((page) => {
        if (generation.current === mine) {
          setListing((now) =>
            now !== null && now.key === current.key
              ? {
                  ...now,
                  sessions: [...now.sessions, ...unseen(now.sessions, page.sessions)],
                  nextCursor: page.nextCursor,
                  loadingMore: false,
                }
              : now,
          );
        }
      })
      .catch((error: unknown) => {
        if (generation.current === mine) {
          setListing((now) =>
            now !== null && now.key === current.key
              ? { ...now, loadingMore: false, failure: classifySessionError(error) }
              : now,
          );
        }
      });
  }, [current, agentName, wantedFolder]);

  const reload = useCallback(() => {
    setListing(null);
    setAttempt((count) => count + 1);
  }, []);

  return {
    status: key === null ? 'idle' : (current?.status ?? 'loading'),
    sessions: current?.sessions ?? [],
    hasMore: current !== null && current.nextCursor !== null,
    loadingMore: current?.loadingMore ?? false,
    failure: current?.failure ?? null,
    loadMore,
    reload,
  };
}
