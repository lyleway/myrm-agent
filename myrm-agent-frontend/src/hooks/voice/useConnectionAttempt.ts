/**
 * [INPUT]
 * - react::useCallback, useRef (POS: a counter that survives renders without causing one)
 *
 * [OUTPUT]
 * - useConnectionAttempt: `begin` starts a connection attempt and makes the earlier one stale, `end` makes the running one stale
 * - ConnectionAttempt: the handle of one attempt (`isCurrent`)
 *
 * [POS]
 * A direct voice hook connects in several awaited steps (token, microphone, provider handshake), and the user can hang
 * up, switch mode or leave the page during any of them. The step that finishes afterwards must release what it just
 * received and go no further. An attempt is the identity that tells such a step apart from the one that is still
 * wanted: a shared "closed" flag cannot, because the next connect resets it for the attempt that was hung up too.
 */

'use client';

import { useCallback, useRef } from 'react';

export interface ConnectionAttempt {
  /** False once the attempt was ended or a newer one began: its steps release what they got and stop. */
  isCurrent: () => boolean;
}

export function useConnectionAttempt(): { begin: () => ConnectionAttempt; end: () => void } {
  const latestRef = useRef(0);

  const begin = useCallback((): ConnectionAttempt => {
    latestRef.current += 1;
    const mine = latestRef.current;
    return { isCurrent: () => latestRef.current === mine };
  }, []);

  const end = useCallback(() => {
    latestRef.current += 1;
  }, []);

  return { begin, end };
}
