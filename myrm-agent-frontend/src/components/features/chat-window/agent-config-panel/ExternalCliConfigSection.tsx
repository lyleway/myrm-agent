'use client';

/**
 * [INPUT]
 * - @/hooks/settings/useStoredConfig::useStoredConfig (POS: the saved external agents, once the manager knows them)
 * - @/services/external-agents::getExternalAgentAuthStatus, resolveExternalCliReadiness (POS: what the deployment runs, and what that means for the saved agents)
 * - @/lib/deploy-mode::isLocalMode (POS: whether CLI processes can be spawned on this host)
 *
 * [OUTPUT]
 * - ExternalCliConfigSection: setup hint of the external CLI tool, plus the one hint that fits whether a backend is configured and can run here
 *
 * [POS]
 * Shown under the external CLI tool toggle. The saved agents decide which hint is true, so nothing is claimed, and the
 * parent is told "unknown", until they are known: an early look would report "no backend configured" for agents that exist.
 */

import Link from '@/lib/router-link';
import { useEffect, useState } from 'react';
import { AlertCircle, Terminal } from 'lucide-react';
import { useStoredConfig } from '@/hooks/settings/useStoredConfig';
import { isLocalMode } from '@/lib/deploy-mode';
import {
  getExternalAgentAuthStatus,
  resolveExternalCliReadiness,
  type ExternalCliReadiness,
} from '@/services/external-agents';

export function ExternalCliConfigSection({
  tPanel,
  onBackendReady,
}: {
  tPanel: (key: string) => string;
  onBackendReady?: (ready: boolean | null) => void;
}) {
  const localOnly = isLocalMode();
  const stored = useStoredConfig('externalAgents');
  const [readiness, setReadiness] = useState<ExternalCliReadiness | null>(null);

  useEffect(() => {
    onBackendReady?.(null);
    if (stored === undefined) {
      return;
    }
    const cancellation = new AbortController();
    (async () => {
      try {
        const statuses = await getExternalAgentAuthStatus();
        const resolved = resolveExternalCliReadiness(stored?.agents ?? [], statuses, localOnly);
        if (!cancellation.signal.aborted) {
          setReadiness(resolved);
          onBackendReady?.(resolved !== 'not_configured');
        }
      } catch {
        if (!cancellation.signal.aborted) {
          // Detection unavailable: claim neither state, so no misleading hint is shown.
          setReadiness(null);
          onBackendReady?.(null);
        }
      }
    })();
    return () => cancellation.abort();
  }, [stored, localOnly, onBackendReady]);

  return (
    <div className="space-y-3 p-3 rounded-xl bg-muted/30 border border-border/50">
      <p className="text-xs text-muted-foreground leading-relaxed">{tPanel('externalCliSetupHint')}</p>
      {!localOnly && (
        <p className="text-xs text-amber-600 dark:text-amber-400 flex items-start gap-1.5">
          <AlertCircle size={12} className="mt-0.5 shrink-0" />
          {tPanel('externalCliLocalOnlyHint')}
        </p>
      )}
      {readiness === 'not_configured' && (
        <p className="text-xs text-amber-600 dark:text-amber-400 flex items-start gap-1.5">
          <AlertCircle size={12} className="mt-0.5 shrink-0" />
          {tPanel('externalCliNoBackendHint')}
        </p>
      )}
      {readiness === 'unavailable' && (
        <p className="text-xs text-amber-600 dark:text-amber-400 flex items-start gap-1.5">
          <AlertCircle size={12} className="mt-0.5 shrink-0" />
          {tPanel('externalCliUnavailableHint')}
        </p>
      )}
      {readiness === 'blocked' && (
        <p className="text-xs text-amber-600 dark:text-amber-400 flex items-start gap-1.5">
          <AlertCircle size={12} className="mt-0.5 shrink-0" />
          {tPanel('externalCliBlockedHint')}
        </p>
      )}
      {readiness === 'ready' && localOnly && (
        <p className="text-xs text-muted-foreground leading-relaxed">{tPanel('externalCliPermissionHint')}</p>
      )}
      <Link
        href="/settings/developer"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-primary hover:text-primary/80 transition-colors"
      >
        <Terminal size={12} />
        {tPanel('externalCliOpenSettings')}
      </Link>
    </div>
  );
}
