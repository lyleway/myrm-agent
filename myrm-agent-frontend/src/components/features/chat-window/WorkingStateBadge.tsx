'use client';

import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/primitives/popover';
import { getWorkingState, type WorkingStateResponse } from '@/services/memory';
import useChatStore from '@/store/useChatStore';
import useConfigStore from '@/store/useConfigStore';

/**
 * Compact inline chip for the persisted cross-session working state.
 *
 * The state itself is injected into the memory context by the server; this chip keeps
 * the saved note one click away in the session header without adding a full-width banner.
 */
export interface WorkingStateBadgeProps {
  chatId?: string;
}

const WorkingStateBadge = memo(({ chatId }: WorkingStateBadgeProps = {}) => {
  const t = useTranslations('chat.workingState');
  const [state, setState] = useState<WorkingStateResponse | null>(null);
  const loading = useChatStore((s) => s.loading);
  const incognito = useChatStore((s) => s.incognitoMode);
  const isMessagesLoaded = useChatStore((s) => s.isMessagesLoaded);
  const memoryEnabled = useConfigStore((s) => s.enableMemory);
  const chatReady = !chatId || isMessagesLoaded;
  const previousLoading = useRef(loading);

  const fetchState = useCallback(async () => {
    try {
      setState(await getWorkingState({ silent: true }));
    } catch {
      setState(null);
    }
  }, []);

  useEffect(() => {
    if (!chatReady || !memoryEnabled || incognito) {
      setState(null);
      return;
    }
    void fetchState();
  }, [chatReady, fetchState, incognito, memoryEnabled]);

  useEffect(() => {
    if (chatReady && memoryEnabled && !incognito && previousLoading.current && !loading) {
      void fetchState();
    }
    previousLoading.current = loading;
  }, [chatReady, fetchState, incognito, loading, memoryEnabled]);

  if (!chatReady || !memoryEnabled || incognito || !state?.content || state.expired) {
    return null;
  }

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="working-state-badge"
          className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-full border border-primary/25 bg-primary/5 px-2.5 text-xs font-medium text-foreground hover:bg-primary/10 transition-colors motion-reduce:transition-none cursor-pointer"
          title={state.content}
        >
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-primary" aria-hidden="true" />
          <span className="whitespace-nowrap">{t('title')}</span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" side="bottom" sideOffset={6} className="w-80 p-3">
        <div className="mb-1.5 text-xs font-medium text-foreground">{t('title')}</div>
        <p className="whitespace-pre-wrap break-words text-sm text-foreground/80">{state.content}</p>
      </PopoverContent>
    </Popover>
  );
});

WorkingStateBadge.displayName = 'WorkingStateBadge';
export default WorkingStateBadge;
