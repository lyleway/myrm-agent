'use client';

import { memo, useEffect } from 'react';
import { AlertTriangle, Brain } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import { useMemoryStore } from '@/store/memory';

interface PendingMemoryBadgeProps {
  onClick?: () => void;
  className?: string;
  showIcon?: boolean;
}

const PendingMemoryBadge = memo<PendingMemoryBadgeProps>(({ onClick, className, showIcon = true }) => {
  const pendingCount = useMemoryStore((state) => state.pendingCount);
  const conflictCount = useMemoryStore((state) => state.conflictCount);
  const fetchPendingMemories = useMemoryStore((state) => state.fetchPendingMemories);

  useEffect(() => {
    // The badge can mount before any pending-list view ran (e.g. straight on a
    // chat route), leaving a pending suggestion invisible. Refresh on mount so
    // the indicator reflects the queue without a detour through settings.
    void fetchPendingMemories(true);
  }, [fetchPendingMemories]);

  const totalCount = pendingCount + conflictCount;

  if (totalCount === 0) {
    return null;
  }

  return (
    <button
      type="button"
      data-testid="pending-memory-badge"
      onClick={onClick}
      className={cn(
        'inline-flex h-7 shrink-0 items-center gap-1 rounded-full border px-2 text-xs font-medium cursor-pointer',
        'transition-colors duration-200 motion-reduce:transition-none',
        conflictCount > 0
          ? 'border-amber-500/35 bg-amber-500/10 text-amber-700 hover:bg-amber-500/15 dark:text-amber-300'
          : 'border-primary/30 bg-primary/10 text-primary hover:bg-primary/15',
        className,
      )}
    >
      {showIcon && (conflictCount > 0 ? <AlertTriangle size={14} /> : <Brain size={14} />)}
      <span className="tabular-nums">{totalCount > 99 ? '99+' : totalCount}</span>
    </button>
  );
});

PendingMemoryBadge.displayName = 'PendingMemoryBadge';

export default PendingMemoryBadge;
