'use client';

/**
 * [INPUT]
 * - @/services/terminal::openTerminalSession, endTerminalSession, classifyTerminalError, isBrowserRemoteFromServer (POS: the REST side)
 *
 * [OUTPUT]
 * - LoginTerminalModel: The login terminal being opened, shown, or why it could not be opened
 * - useLoginTerminalSession: Opens the official login of an agent's CLI to fit the view, and ends it when the view is left
 *
 * [POS]
 * Lifecycle of the terminal that runs an agent's login. Unlike a chat's shell it is not kept: it exists for one sign-in, so
 * leaving the screen (or starting over) ends it, and a login CLI never lingers waiting for a code nobody will type. The
 * agent and account are fixed for the life of the hook: a screen for another login is a new mount (it is keyed by them).
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  classifyTerminalError,
  endTerminalSession,
  isBrowserRemoteFromServer,
  openTerminalSession,
  type TerminalRequestFailure,
  type TerminalSize,
} from '@/services/terminal';

export type LoginTerminalModel =
  | { phase: 'opening' }
  | { phase: 'attached'; sessionId: string }
  | { phase: 'failed'; failure: TerminalRequestFailure };

export interface LoginTerminal {
  model: LoginTerminalModel;
  /** The view's size. The terminal is opened to fit it, so nothing opens before the first report. */
  reportSize: (size: TerminalSize) => void;
  /** Ends the current login terminal and opens a fresh one. */
  restart: () => void;
}

interface LoginTerminalTarget {
  backend: string;
  /** The named account to log in to; absent: the login the CLI keeps on this machine. */
  account?: string;
}

const ignoreFailure = () => undefined;

export function useLoginTerminalSession({ backend, account }: LoginTerminalTarget): LoginTerminal {
  const [model, setModel] = useState<LoginTerminalModel>({ phase: 'opening' });
  const [sized, setSized] = useState(false);
  const sizeRef = useRef<TerminalSize | null>(null);
  const sessionRef = useRef<string | null>(null);
  const aliveRef = useRef(true);
  const openingRef = useRef(false);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      const sessionId = sessionRef.current;
      sessionRef.current = null;
      if (sessionId) {
        void endTerminalSession(sessionId).catch(ignoreFailure);
      }
    };
  }, []);

  useEffect(() => {
    const size = sizeRef.current;
    if (model.phase !== 'opening' || !sized || !size || openingRef.current) {
      return;
    }
    openingRef.current = true;
    openTerminalSession({ kind: 'login', backend, account, remote: isBrowserRemoteFromServer(), ...size })
      .then((session) => {
        if (aliveRef.current) {
          sessionRef.current = session.id;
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
  }, [model.phase, sized, backend, account]);

  const reportSize = useCallback((size: TerminalSize) => {
    sizeRef.current = size;
    setSized(true);
  }, []);

  const restart = useCallback(() => {
    const sessionId = sessionRef.current;
    sessionRef.current = null;
    if (sessionId) {
      void endTerminalSession(sessionId).catch(ignoreFailure);
    }
    setModel({ phase: 'opening' });
  }, []);

  return { model, reportSize, restart };
}
