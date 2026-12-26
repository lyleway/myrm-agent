'use client';

/**
 * [INPUT]
 * @/store/useBrowserInspectorStore::useBrowserInspectorStore (POS: Browser Inspector state management; selectScopedBrowserViewData)
 * @/store/useChatStore::useChatStore (POS: Active chat session identification)
 *
 * [OUTPUT]
 * BrowserInspectorToggle: Floating toggle button with hover micro peek thumbnail.
 *
 * [POS]
 * Browser Inspector satellite control. Renders toggle button and desktop hover micro peek thumbnail.
 */

import React, { useState } from 'react';
import { cn } from '@/lib/utils/classnameUtils';
import { ScanSearch } from 'lucide-react';
import { useTranslations } from 'next-intl';
import useBrowserInspectorStore, { selectScopedBrowserViewData } from '@/store/useBrowserInspectorStore';
import useChatStore from '@/store/useChatStore';
import { useClosePanelOnChatSwitch } from '@/hooks/inspector/useClosePanelOnChatSwitch';

const BrowserInspectorToggle: React.FC = () => {
  const t = useTranslations('chat.browserInspector');
  const { isBrowserActive, isOpen, togglePanel, closePanel, viewData, terminalViewData } = useBrowserInspectorStore();
  const chatId = useChatStore((state) => state.chatId?.trim() ?? '');
  const [isHovered, setIsHovered] = useState(false);

  useClosePanelOnChatSwitch(chatId, isOpen, closePanel);

  const effectiveViewData = viewData ?? terminalViewData;
  const scopedViewData = selectScopedBrowserViewData(effectiveViewData, chatId);
  const hasScopedView = Boolean(scopedViewData);

  if (!isBrowserActive && !hasScopedView) {
    return null;
  }

  return (
    <div
      className="relative inline-flex shrink-0 group"
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      {/* Desktop Hover Micro Peek Thumbnail (drops downward from header so it never covers the composer) */}
      {isHovered && scopedViewData?.screenshotBase64 && !isOpen && (
        <div
          data-testid="browser-inspector-peek-thumbnail"
          className={cn(
            'absolute top-full right-0 mt-2 z-50 hidden sm:flex flex-col',
            'w-48 p-2 rounded-xl border border-border bg-popover text-popover-foreground shadow-lg',
            'pointer-events-none select-none',
          )}
        >
          <div className="flex items-center justify-between gap-1.5 mb-1.5 px-0.5">
            <div className="flex items-center gap-1 min-w-0">
              <span
                className={cn(
                  'w-1.5 h-1.5 rounded-full shrink-0',
                  isBrowserActive ? 'bg-emerald-500 animate-pulse' : 'bg-amber-500',
                )}
              />
              <span className="text-[10px] font-medium tracking-wide uppercase text-muted-foreground">
                {isBrowserActive ? 'Live' : 'Snapshot'}
              </span>
            </div>
            {scopedViewData.pageTitle && (
              <span
                className="text-[10px] text-muted-foreground truncate max-w-[80px]"
                title={scopedViewData.pageTitle}
              >
                {scopedViewData.pageTitle}
              </span>
            )}
          </div>

          <div className="relative w-full aspect-video rounded-lg overflow-hidden border border-border/60 bg-muted/40">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={`data:${scopedViewData.mimeType};base64,${scopedViewData.screenshotBase64}`}
              alt={scopedViewData.pageTitle || t('livePeekAlt')}
              className="w-full h-full object-cover"
              draggable={false}
            />
          </div>

          {scopedViewData.pageUrl && (
            <span className="mt-1 text-[9px] font-mono text-muted-foreground/70 truncate block px-0.5">
              {scopedViewData.pageUrl}
            </span>
          )}
        </div>
      )}

      <button
        type="button"
        onClick={togglePanel}
        data-testid="browser-inspector-toggle-button"
        className={cn(
          'relative inline-flex h-7 w-7 items-center justify-center rounded-full border transition-colors duration-200 motion-reduce:transition-none cursor-pointer',
          isOpen
            ? 'border-primary/40 bg-primary text-primary-foreground'
            : 'border-border/60 bg-card text-foreground hover:bg-muted',
        )}
        title={t('toggleTitle')}
        aria-label={t('toggleTitle')}
      >
        <ScanSearch size={14} />
        {isBrowserActive && (
          <span className="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-emerald-500 ring-2 ring-background animate-pulse" />
        )}
      </button>
    </div>
  );
};

export default React.memo(BrowserInspectorToggle);
