'use client';

import React from 'react';
import { cn } from '@/lib/utils/classnameUtils';
import { Circle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import useBrowserRecordingStore from '@/store/useBrowserRecordingStore';
import useBrowserInspectorStore from '@/store/useBrowserInspectorStore';

const BrowserRecordingToggle: React.FC = () => {
  const t = useTranslations('chat.browserRecording');
  const { isOpen, status, togglePanel, steps } = useBrowserRecordingStore();
  const isBrowserActive = useBrowserInspectorStore((s) => s.isBrowserActive);

  const isActive = status === 'recording' || status === 'paused';

  if (!isBrowserActive && !isActive) {
    return null;
  }

  return (
    <button
      type="button"
      onClick={togglePanel}
      className={cn(
        'inline-flex h-7 shrink-0 items-center justify-center gap-1 rounded-full border px-2 text-xs transition-colors duration-200 motion-reduce:transition-none cursor-pointer',
        isOpen || isActive
          ? 'border-destructive/40 bg-destructive text-destructive-foreground'
          : 'border-border/60 bg-card text-foreground hover:bg-muted',
        isActive && !isOpen && 'animate-pulse',
      )}
      title={t('toggleLabel')}
      aria-label={t('toggleTitle')}
    >
      <Circle size={12} fill={isActive ? 'currentColor' : 'none'} />
      {isActive && steps.length > 0 && <span className="font-mono font-semibold tabular-nums">{steps.length}</span>}
    </button>
  );
};

export default React.memo(BrowserRecordingToggle);
