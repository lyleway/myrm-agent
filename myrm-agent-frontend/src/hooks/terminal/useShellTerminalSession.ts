'use client';

/**
 * [INPUT]
 * - @/services/terminal::listTerminalSessions, openTerminalSession, endTerminalSession, classifyTerminalError (POS: the REST side)
 *
 * [OUTPUT]
 * - ShellTerminalModel: Which terminal of a chat the panel shows, or why it shows none
 * - useShellTerminalSession: Finds the chat's running shell or opens one to fit the view, starts and ends it on request
 *
 * [POS]
 * Lifecycle of the shell a chat's workbench shows. A terminal outlives its view on the server, so leaving the tab and coming
 * back finds the same shell again; only an explicit end (or the shell exiting) lets it go. A terminal opened by a view
 * that has been left in the meantime is ended at once, so a quick glance at the tab leaves nothing running. The chat is
 * fixed for the life of the hook: the workbench mounts the tab per chat (`key={chatId}`), so a shell is never shown for
 * another chat.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  classifyTerminalError,
  endTerminalSession,
  listTerminalSessions,
  openTerminalSession,
  type TerminalRequestFailure,
  type TerminalSize,
} from '@/services/terminal';

export type ShellTerminalModel =
  | { phase: 'looking' }
  | { phase: 'opening' }
  | { phase: 'attached'; sessionId: string }
  | { phase: 'empty' }
  | { phase: 'failed'; failure: TerminalRequestFailure };

export interface ShellTerminal {
  model: ShellTerminalModel;
  /** The view's size. A terminal is opened to fit it, so nothing opens before the first report. */
  reportSize: (size: TerminalSize) => void;
  /** Opens a fresh shell; a previous one that has ended is let go. */
  start: () => void;
  /** Ends the shell; false when the server could not, in which case the shell is still shown. */
  end: () => Promise<boolean>;
}

const ignoreFailure = () => undefined;

export function useShellTerminalSession(chatId: string): ShellTerminal {
  const [model, setModel] = useState<ShellTerminalModel>({ phase: 'looking' });
  const [sized, setSized] = useState(false);
  const sizeRef = useRef<TerminalSize | null>(null);
  const aliveRef = useRef(true);
  const openingRef = useRef(false);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  // Looking has no side effect, so a view left in the meantime can simply ignore the answer.
  useEffect(() => {
    let cancelled = false;
    listTerminalSessions(chatId)
      .then((sessions) => {
        if (cancelled) {
          return;
        }
        const running = sessions.filter((session) => session.kind === 'shell' && session.exitCode === null);
        const latest = running[running.length - 1];
        setModel(latest ? { phase: 'attached', sessionId: latest.id } : { phase: 'opening' });
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setModel({ phase: 'failed', failure: classifyTerminalError(error) });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [chatId]);

  useEffect(() => {
    const size = sizeRef.current;
    if (model.phase !== 'opening' || !sized || !size || openingRef.current) {
      return;
    }
    openingRef.current = true;
    openTerminalSession({ kind: 'shell', chatId, ...size })
      .then((session) => {
        if (aliveRef.current) {
          setModel({ phase: 'attached', sessionId: session.id });
        } else {
          void endTerminalSession(session.id).catch(ignoreFailure);
        }
      })
      .catch((error: unknown) => {
        if (aliveRef.current) {
          setModel({ phase: 'failed', failure: classifyTerminalError(error) });
        }
      })
      .finally(() => {
        openingRef.current = false;
      });
  }, [model.phase, sized, chatId]);

  const reportSize = useCallback((size: TerminalSize) => {
    sizeRef.current = size;
    setSized(true);
  }, []);

  const start = useCallback(() => {
    if (model.phase === 'attached') {
      void endTerminalSession(model.sessionId).catch(ignoreFailure);
    }
    setModel({ phase: 'opening' });
  }, [model]);

  const end = useCallback(async () => {
    if (model.phase !== 'attached') {
      return true;
    }
    try {
      await endTerminalSession(model.sessionId);
    } catch {
      return false;
    }
    setModel({ phase: 'empty' });
    return true;
  }, [model]);

  return { model, reportSize, start, end };
}
