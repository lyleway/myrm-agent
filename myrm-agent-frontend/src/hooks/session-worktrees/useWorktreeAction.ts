'use client';

/**
 * [INPUT]
 * - @/services/sessionWorktrees::classifyWorktreeError (POS: names why a request failed)
 * - ./useWorktreeFailureText (POS: the sentence for a failure)
 *
 * [OUTPUT]
 * - useWorktreeAction: `run` an action with a busy flag and the failure it ended in, worded for the user
 *
 * [POS]
 * The part every dialog about the copies repeats: one request at a time, a failure said in the user's language. The
 * failure itself is also handed to the caller, for the dialog that has to read more than a reason (a removal that was
 * refused says how many files it would have lost).
 */

import { useState } from 'react';
import { classifyWorktreeError } from '@/services/sessionWorktrees';
import { useWorktreeFailureText } from './useWorktreeFailureText';

export interface WorktreeAction {
  busy: boolean;
  /** The sentence for the last failure, or null. */
  error: string | null;
  /** Runs the action; the value it resolved with, or `undefined` when it failed (`onError` gets the failure). */
  run: <T>(action: () => Promise<T>, onError?: (error: unknown) => void) => Promise<T | undefined>;
  clearError: () => void;
}

export function useWorktreeAction(): WorktreeAction {
  const failureText = useWorktreeFailureText();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run: WorktreeAction['run'] = async (action, onError) => {
    setBusy(true);
    setError(null);
    try {
      return await action();
    } catch (failure) {
      setError(failureText(classifyWorktreeError(failure)));
      onError?.(failure);
      return undefined;
    } finally {
      setBusy(false);
    }
  };

  return { busy, error, run, clearError: () => setError(null) };
}
