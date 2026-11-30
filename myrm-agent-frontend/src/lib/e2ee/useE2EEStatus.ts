import { useEffect, useMemo, useState } from 'react';
import { E2EEHandshakeError, type E2EEHandshakeFailure } from '@/lib/e2ee/errors';
import { computeE2EEFingerprint } from '@/lib/e2ee/fingerprint';
import { E2EE_ALGORITHM } from '@/lib/e2ee/protocol';
import { getE2EESession } from '@/lib/e2ee/sessionManager';
import { ensureMobileE2EE } from '@/lib/mobileRemote';

export type E2EEStatus = {
  established: boolean;
  fingerprint: string | null;
  algorithm: string;
  sessionIdPrefix: string | null;
  /** Why the secure connection could not be opened; `null` while it is open or the page has no desktop key. */
  error: E2EEHandshakeFailure | null;
};

/**
 * Track mobile E2EE handshake state for UI indicators.
 * Returns fingerprint / algorithm / error so consumers only need this hook.
 */
export function useE2EEStatus(): E2EEStatus {
  const [established, setEstablished] = useState(() => getE2EESession() !== null);
  const [error, setError] = useState<E2EEHandshakeFailure | null>(null);

  useEffect(() => {
    let cancelled = false;
    void ensureMobileE2EE()
      .then((session) => {
        if (!cancelled && session) {
          setEstablished(true);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled && err instanceof E2EEHandshakeError) {
          setError(err.reason);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const session = established ? getE2EESession() : null;
  const fingerprint = useMemo(() => (session ? computeE2EEFingerprint(session.serverPublicKey) : null), [session]);

  return {
    established,
    fingerprint,
    algorithm: E2EE_ALGORITHM,
    sessionIdPrefix: session ? session.sessionId.slice(0, 8) : null,
    error,
  };
}
