'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { IconCheckCircle, IconX } from '@/components/features/icons/PremiumIcons';

type IdleStatus = 'working' | 'completed' | 'notification' | 'error' | 'idle';

interface IdleStatusData {
  session_id: string;
  status: IdleStatus;
  task_name?: string;
  progress_pct?: number;
  data?: { count?: number };
}

/** Statuses each idle task has a localized label for (`backgroundTasks.idleStatus.<task>.<status>`). */
const IDLE_TASK_LABELS: ReadonlyMap<string, readonly IdleStatus[]> = new Map([
  ['cognitive_consolidation', ['working', 'completed']],
  ['cognitive_subsumption', ['working', 'completed', 'notification']],
  ['context_compaction', ['working', 'completed']],
]);

export function LifeStatusCapsule({ currentSessionId }: { currentSessionId: string | null }) {
  const tBackgroundTasks = useTranslations('backgroundTasks');
  const [statusData, setStatusData] = useState<IdleStatusData | null>(null);

  const resolveLabel = (data: IdleStatusData): string => {
    if (data.status === 'error') {
      return tBackgroundTasks('idleStatus.error');
    }
    const supported = data.task_name ? IDLE_TASK_LABELS.get(data.task_name) : undefined;
    if (data.task_name && supported?.includes(data.status)) {
      return tBackgroundTasks(`idleStatus.${data.task_name}.${data.status}`, { count: data.data?.count ?? 0 });
    }
    return tBackgroundTasks('processingCapsule');
  };

  useEffect(() => {
    const handleIdleStatus = (e: CustomEvent<IdleStatusData>) => {
      const data = e.detail;
      // Only show status if it belongs to the current session (or no session filter is applied if you want it global)
      if (data.session_id === currentSessionId || data.session_id === 'global' || data.status === 'idle') {
        if (data.status === 'idle') {
          // Keep it around for a moment then fade out, or just hide immediately
          setStatusData(null);
        } else {
          setStatusData(data);
        }
      }
    };

    window.addEventListener('idle-status', handleIdleStatus as EventListener);
    return () => {
      window.removeEventListener('idle-status', handleIdleStatus as EventListener);
    };
  }, [currentSessionId]);

  if (!statusData) {
    return null;
  }

  return (
    <output
      aria-live="polite"
      className="inline-flex h-7 max-w-[14rem] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-primary/25 bg-card px-2.5 text-xs text-foreground"
    >
      {statusData.status === 'working' && (
        <span className="relative flex h-2 w-2 shrink-0">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-primary" />
        </span>
      )}
      {(statusData.status === 'completed' || statusData.status === 'notification') && (
        <span className="shrink-0 text-emerald-600 dark:text-emerald-400">
          <IconCheckCircle />
        </span>
      )}
      {statusData.status === 'error' && (
        <span className="shrink-0 text-destructive-text">
          <IconX />
        </span>
      )}

      <span className="min-w-0 truncate font-medium">{resolveLabel(statusData)}</span>

      {typeof statusData.progress_pct === 'number' && (
        <span className="shrink-0 tabular-nums text-muted-foreground">{statusData.progress_pct}%</span>
      )}
    </output>
  );
}
