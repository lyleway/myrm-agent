'use client';

/**
 * [INPUT]
 * - @/services/terminal::getTerminalAvailability (POS: whether this connection is offered a terminal)
 *
 * [OUTPUT]
 * - TerminalAvailabilityState: loading, offered, or not offered with the reason
 * - useTerminalAvailability: Asks when enabled, once per time it becomes enabled
 *
 * [POS]
 * Decides whether a screen offers a real terminal or its fallback. A failed question counts as "not offered" (an older
 * server answers 404, a dropped request answers nothing): the fallback always works, a terminal that cannot start does not.
 * A screen that only needs the answer while it is open (a dialog) passes `enabled`, so closed ones ask nothing.
 */

import { useEffect, useState } from 'react';
import { getTerminalAvailability, type TerminalUnavailableReason } from '@/services/terminal';

export type TerminalAvailabilityState =
  | { status: 'loading' }
  | { status: 'available' }
  | { status: 'unavailable'; reason: TerminalUnavailableReason | 'unknown' };

const LOADING: TerminalAvailabilityState = { status: 'loading' };

export function useTerminalAvailability(enabled = true): TerminalAvailabilityState {
  const [answer, setAnswer] = useState<TerminalAvailabilityState | null>(null);

  useEffect(() => {
    if (!enabled) {
      return undefined;
    }
    let cancelled = false;
    getTerminalAvailability()
      .then((availability) => {
        if (!cancelled) {
          setAnswer(
            availability.available
              ? { status: 'available' }
              : { status: 'unavailable', reason: availability.reason ?? 'unknown' },
          );
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAnswer({ status: 'unavailable', reason: 'unknown' });
        }
      });
    return () => {
      cancelled = true;
      // The next time it is enabled is a new question: the old answer must not stand in for it.
      setAnswer(null);
    };
  }, [enabled]);

  return enabled && answer ? answer : LOADING;
}
